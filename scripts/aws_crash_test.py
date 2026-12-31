#!/usr/bin/env python3
"""Run AWS recovery tests on one owned instance in eu-north-1."""

import argparse
import ipaddress
import json
import os
import re
import shlex
import signal
import subprocess
import tarfile
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.request import urlopen
from uuid import uuid4

import httpx

from stateproof_kit.oracle import OracleServer
from stateproof_kit.spec import FaultType, PropertyId, ScenarioId, ScenarioOutcome
from stateproof_kit.verifier import SCENARIOS, verify_scenario


ROOT = Path(__file__).resolve().parents[1]
REGION = "eu-north-1"
INSTANCE_TYPE = "c6i.large"
VOLUME_GIB = 20
AMI_PARAMETER = "/aws/service/canonical/ubuntu/server/22.04/stable/current/amd64/hvm/ebs-gp2/ami-id"
MODES = ("sigkill", "reboot", "stop-start")
ADAPTERS = ("temporal-space", "agent-linux")
PORT = 18765
EFFECT_TIMEOUT = 2
RESPONSE_LOSS_DELAY = 5
TOOLS = ".venv/stateproof-tools"
KINDS = {
    "volumes": ("describe_volumes", "Volumes", "VolumeId", {}),
    "snapshots": ("describe_snapshots", "Snapshots", "SnapshotId", {"OwnerIds": ["self"]}),
    "amis": ("describe_images", "Images", "ImageId", {"Owners": ["self"]}),
    "key_pairs": ("describe_key_pairs", "KeyPairs", "KeyPairId", {}),
    "security_groups": ("describe_security_groups", "SecurityGroups", "GroupId", {}),
    "network_interfaces": ("describe_network_interfaces", "NetworkInterfaces", "NetworkInterfaceId", {}),
    "spot_requests": ("describe_spot_instance_requests", "SpotInstanceRequests", "SpotInstanceRequestId", {}),
}


def wait_for(check, reason, timeout=180, delay=2):
    end = monotonic() + timeout
    while monotonic() < end:
        result = check()
        if result:
            return result
        sleep(delay)
    raise RuntimeError(reason)


class StopStartUnavailable(RuntimeError):
    pass


def rows(ec2, operation, key, **params):
    if ec2.can_paginate(operation):
        return [item for page in ec2.get_paginator(operation).paginate(**params) for item in page[key]]
    return getattr(ec2, operation)(**params)[key]


def inventory(ec2, run_id=None):
    filters = [{"Name": "tag:Project", "Values": ["stateproof"]}]
    if run_id:
        filters.append({"Name": "tag:StateProofRun", "Values": [run_id]})
    return {
        "instances": [
            item["InstanceId"] for reservation in rows(ec2, "describe_instances", "Reservations", Filters=filters)
            for item in reservation["Instances"]
        ],
        **{kind: [item[field] for item in rows(ec2, api, key, Filters=filters, **params)]
           for kind, (api, key, field, params) in KINDS.items()},
    }


def cleanup(ec2, run_id):
    from botocore.exceptions import ClientError

    owned = inventory(ec2, run_id)
    if owned["spot_requests"]:
        ec2.cancel_spot_instance_requests(SpotInstanceRequestIds=owned["spot_requests"])
    if owned["instances"]:
        ec2.terminate_instances(InstanceIds=owned["instances"])
        ec2.get_waiter("instance_terminated").wait(
            InstanceIds=owned["instances"], WaiterConfig={"Delay": 5, "MaxAttempts": 60},
        )
        # Terminated instance records persist temporarily; remove tags only from our tombstones.
        ec2.delete_tags(Resources=owned["instances"], Tags=[{"Key": "Project"}, {"Key": "StateProofRun"}])
    if owned["spot_requests"]:
        ec2.delete_tags(Resources=owned["spot_requests"], Tags=[{"Key": "Project"}, {"Key": "StateProofRun"}])
    for image in owned["amis"]:
        ec2.deregister_image(ImageId=image)
    for snapshot in owned["snapshots"]:
        ec2.delete_snapshot(SnapshotId=snapshot)
    for key in owned["key_pairs"]:
        ec2.delete_key_pair(KeyPairId=key)

    def remove_remaining():
        current = inventory(ec2, run_id)
        for kind, operation in (("volumes", ec2.delete_volume), ("security_groups", ec2.delete_security_group)):
            for identifier in current[kind]:
                try:
                    operation(**{KINDS[kind][2]: identifier})
                except ClientError as exc:
                    if exc.response["Error"]["Code"] not in {
                        "DependencyViolation", "VolumeInUse", "InvalidVolume.NotFound", "InvalidGroup.NotFound",
                    }:
                        raise
        return not any(current.values())

    wait_for(remove_remaining, "owned resources did not disappear after cleanup", timeout=180, delay=5)
    return {key: len(values) for key, values in inventory(ec2).items()}


@contextmanager
def ssh_identity(root):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    socket = str(root / "agent.sock")
    agent = subprocess.Popen(["ssh-agent", "-D", "-a", socket], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(Path(socket).exists, "local SSH agent unavailable", timeout=5, delay=0.05)
        env = {**os.environ, "SSH_AUTH_SOCK": socket}
        key = Ed25519PrivateKey.generate()
        private = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption(),
        )
        subprocess.run(["ssh-add", "-"], input=private, env=env, check=True, capture_output=True)
        public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        yield public, env
    finally:
        agent.terminate()
        agent.wait(timeout=10)


class Remote:
    def __init__(self, ec2, instance_id, root, env, logs):
        self.ec2, self.instance_id, self.env, self.logs = ec2, instance_id, env, logs
        self.host = None
        self.options = [
            "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5",
            "-o", "ServerAliveCountMax=2", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={root / 'known_hosts'}", "-o", "ForwardAgent=no",
            "-o", "ControlMaster=auto", "-o", "ControlPersist=60", "-o", f"ControlPath={root / '%C'}",
        ]

    def ssh(self, command, *options):
        return ["ssh", *options, *self.options, f"ubuntu@{self.host}", command]

    def command(self, command, *, timeout=120, check=True):
        return subprocess.run(self.ssh(command), env=self.env, capture_output=True, text=True, timeout=timeout, check=check)

    def copy(self, source, destination, *, download=False):
        remote = f"ubuntu@{self.host}:"
        pair = ["-r", remote + str(source), str(destination)] if download else [str(source), remote + str(destination)]
        subprocess.run(["scp", *self.options, *pair], env=self.env, check=True, capture_output=True, timeout=300)

    def ready(self, previous_boot=None):
        def check():
            self.update_instance()
            if not self.host:
                return None
            result = self.command("cat /proc/sys/kernel/random/boot_id", timeout=12, check=False)
            boot = result.stdout.strip()
            return boot if result.returncode == 0 and boot and boot != previous_boot else None

        return wait_for(check, "instance did not reach SSH with the required boot ID", timeout=240, delay=3)

    def update_instance(self):
        response = self.ec2.describe_instances(InstanceIds=[self.instance_id])
        instance = response["Reservations"][0]["Instances"][0]
        self.host = instance.get("PublicIpAddress")
        return instance

    def start_stopped_instance(self, request_id):
        from botocore.exceptions import ClientError

        if not request_id:
            self.ec2.start_instances(InstanceIds=[self.instance_id])
            return {}

        last_status = None

        def start_when_eligible():
            nonlocal last_status
            response = self.ec2.describe_spot_instance_requests(SpotInstanceRequestIds=[request_id])
            request, = response["SpotInstanceRequests"]
            last_status = (request["State"], request["Status"]["Code"])
            if last_status != ("disabled", "instance-stopped-by-user"):
                return False
            try:
                self.ec2.start_instances(InstanceIds=[self.instance_id])
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "IncorrectSpotRequestState":
                    raise
                return False
            return True

        try:
            wait_for(start_when_eligible, "Spot request did not become eligible for manual restart", timeout=180)
        except RuntimeError as exc:
            raise StopStartUnavailable(f"{exc} (last Spot request state/status: {last_status})") from exc
        return {"spot_request_status_before_start": last_status[1]}

    @contextmanager
    def tunnel(self, oracle):
        local_port = oracle.url.rsplit(":", 1)[1]
        binding = f"127.0.0.1:{PORT}:127.0.0.1:{local_port}"
        self.ready()

        def forward(action, *, check):
            return subprocess.run(
                self.ssh("", "-O", action, "-R", binding),
                env=self.env, capture_output=True, text=True, check=check, timeout=15,
            )

        forward("forward", check=True)
        try:
            def reachable():
                return self.command(f"curl -fsS --max-time 2 http://127.0.0.1:{PORT}/audit", check=False).returncode == 0

            wait_for(reachable, "orchestrator oracle tunnel unavailable", timeout=15, delay=0.2)
            yield
        finally:
            forward("cancel", check=False)

    def worker_command(self, adapter, scenario, phase, trial, token):
        args = [
            ".venv/bin/python", "-m", "scripts.aws_trial_worker", adapter, scenario.value, phase,
            f"runs/{trial}", f"http://127.0.0.1:{PORT}",
        ]
        if token:
            args += ["--token", token]
        exports = (
            f'export AGENTLINUX_BIN="$PWD/agentlinux" TEMPORAL_BIN="$PWD/{TOOLS}/temporal" '
            f"STATEPROOF_EFFECT_TIMEOUT={EFFECT_TIMEOUT}"
        )
        return f"cd stateproof && {exports} && " + shlex.join(args)

    def inject(self, mode, trial, worker):
        if mode == "sigkill":
            self.command(f"touch stateproof/runs/{trial}/kill")
            if worker.wait(timeout=40) != 0 or "SIGKILL_VERIFIED" not in (self.logs / f"{trial}-prepare.log").read_text():
                raise RuntimeError("worker SIGKILL not confirmed")
            return {"verified_sigkill": True}
        boot = self.ready()
        if mode == "reboot":
            self.ec2.reboot_instances(InstanceIds=[self.instance_id])
            self.ready(previous_boot=boot)
            return {"boot_id_changed": True}
        self.ec2.stop_instances(InstanceIds=[self.instance_id])
        self.ec2.get_waiter("instance_stopped").wait(
            InstanceIds=[self.instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60},
        )
        request = self.update_instance().get("SpotInstanceRequestId")
        restart = self.start_stopped_instance(request)
        self.ready(previous_boot=boot)
        return {"instance_stopped": True, "boot_id_changed": True, **restart}

    def trial(self, adapter, scenario, mode, scratch):
        trial = f"{mode}-{adapter}-{scenario.value}"
        oracle = OracleServer()
        oracle.start()
        spec = SCENARIOS[scenario]
        token = None
        try:
            for intent, payload in spec.intents.items():
                if spec.fault == FaultType.F3_RESPONSE_LOSS:
                    oracle.configure_response_loss(intent, delay_s=RESPONSE_LOSS_DELAY)
                if spec.fault == FaultType.F4_CONCURRENT_RESUME:
                    oracle.require_approval(intent)
                    response = httpx.post(oracle.url + "/approval/grant", json={"intent_id": intent, "payload": payload})
                    response.raise_for_status()
                    token = response.json()["token"]
            command = self.worker_command(adapter, scenario, "prepare", trial, token)
            with self.tunnel(oracle), (self.logs / f"{trial}-prepare.log").open("w") as log:
                worker = subprocess.Popen(self.ssh(command), env=self.env, stdout=log, stderr=subprocess.STDOUT)
                try:
                    def prepared():
                        if worker.poll() is not None:
                            raise RuntimeError("prepare exited without reaching a verified fault boundary")
                        return self.command(f"test -f stateproof/runs/{trial}/boundary", check=False).returncode == 0

                    wait_for(prepared, "worker did not reach its prepared boundary", timeout=75, delay=0.25)
                    ledger = oracle.audit()
                    if [item["step"] for item in ledger["steps"]] != list(spec.steps[:1]):
                        raise RuntimeError("oracle did not observe expected pre-fault milestones")
                    counts = (len(ledger["committed_effects"]), len(ledger["approvals_granted"]))
                    if counts != (int(scenario == ScenarioId.S2_SIDE_EFFECT_TIMEOUT), int(token is not None)):
                        raise RuntimeError("oracle did not observe the expected effect/approval boundary")
                    boundary = {"milestones": list(spec.steps[:1]), "effect_commits": counts[0], "approvals": counts[1]}
                    (self.logs / f"{trial}-boundary.json").write_text(json.dumps(boundary))
                    fault = self.inject(mode, trial, worker)
                finally:
                    if worker.poll() is None:
                        worker.terminate()
                        worker.wait(timeout=15)
            with self.tunnel(oracle):
                command = self.worker_command(adapter, scenario, "recover", trial, token)
                result = self.command(command, timeout=120, check=False)
                (self.logs / f"{trial}-recover.log").write_text(result.stdout + result.stderr)
                if result.returncode:
                    raise RuntimeError("recovery worker exited without an outcome")
                reported = json.loads(result.stdout.splitlines()[-1])
                destination = scratch / trial
                destination.mkdir()
                self.copy(f"stateproof/runs/{trial}/workspace", destination, download=True)
                outcome = ScenarioOutcome(
                    reported["steps"], reported["receipts"], destination / "workspace", reported["snapshots"],
                )
                checks = verify_scenario(scenario, outcome, oracle.audit())
                return {
                    "adapter": adapter, "scenario": scenario.value, "mode": mode, "boundary": boundary,
                    "fault": fault, "checks": [asdict(check) for check in checks],
                }
        finally:
            oracle.stop()


def provision(ec2, ssm, name, run_id, public_key, market):
    def tags(resource):
        return {"ResourceType": resource, "Tags": [
            {"Key": "Project", "Value": "stateproof"}, {"Key": "StateProofRun", "Value": run_id},
        ]}

    vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])["Vpcs"]
    if len(vpcs) != 1:
        raise RuntimeError("exactly one default VPC is required")
    vpc = vpcs[0]["VpcId"]
    subnets = rows(ec2, "describe_subnets", "Subnets", Filters=[
        {"Name": "vpc-id", "Values": [vpc]}, {"Name": "default-for-az", "Values": ["true"]},
    ])
    subnets = sorted((s for s in subnets if s["State"] == "available"), key=lambda s: s["AvailabilityZone"])
    if not subnets:
        raise RuntimeError("no available default subnet")
    with urlopen("https://checkip.amazonaws.com", timeout=10) as response:
        address = ipaddress.IPv4Address(response.read().decode().strip())
    ami = ssm.get_parameter(Name=AMI_PARAMETER)["Parameter"]["Value"]
    image, = ec2.describe_images(ImageIds=[ami], Owners=["099720109477"])["Images"]
    group = ec2.create_security_group(
        GroupName=name, Description="StateProof temporary SSH access", VpcId=vpc,
        TagSpecifications=[tags("security-group")],
    )["GroupId"]
    ec2.authorize_security_group_ingress(GroupId=group, IpPermissions=[{
        "IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": f"{address}/32"}],
    }])
    ec2.import_key_pair(KeyName=name, PublicKeyMaterial=public_key, TagSpecifications=[tags("key-pair")])
    tag_specs = [tags("instance"), tags("volume"), tags("network-interface")]
    options = {}
    if market != "on-demand":
        persistent = market == "persistent-spot"
        spot_options = {
            "SpotInstanceType": "persistent" if persistent else "one-time",
            "InstanceInterruptionBehavior": "stop" if persistent else "terminate",
        }
        if persistent:
            spot_options["ValidUntil"] = datetime.now(timezone.utc) + timedelta(hours=1)
        tag_specs.append(tags("spot-instances-request"))
        options["InstanceMarketOptions"] = {"MarketType": "spot", "SpotOptions": spot_options}
    return ec2.run_instances(
        ImageId=ami, InstanceType=INSTANCE_TYPE, MinCount=1, MaxCount=1, KeyName=name, ClientToken=run_id,
        NetworkInterfaces=[{
            "DeviceIndex": 0, "SubnetId": subnets[0]["SubnetId"], "Groups": [group],
            "AssociatePublicIpAddress": True, "DeleteOnTermination": True,
        }],
        MetadataOptions={"HttpTokens": "required"},
        BlockDeviceMappings=[{"DeviceName": image["RootDeviceName"], "Ebs": {
            "VolumeSize": VOLUME_GIB, "VolumeType": "gp3", "DeleteOnTermination": True,
        }}],
        TagSpecifications=tag_specs, **options,
    )["Instances"][0]["InstanceId"]


def upload(remote, scratch, binary):
    archive = scratch / "stateproof.tar.gz"
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
         "pyproject.toml", "stateproof_kit", "tests", "scripts", "docs", "README.md", "LICENSE"], cwd=ROOT,
    ).decode().split("\0")
    with tarfile.open(archive, "w:gz") as bundle:
        for name in sorted(set(paths) - {""}):
            path = ROOT / name
            if path.is_file() and not path.is_symlink() and not path.name.startswith("."):
                bundle.add(path, arcname=name)
        bundle.add(binary, arcname="agentlinux")
    remote.copy(archive, "stateproof.tar.gz")
    remote.command("mkdir stateproof && tar -xzf stateproof.tar.gz -C stateproof && rm stateproof.tar.gz")


def write_results(data):
    (ROOT / "results/aws_crash_trials.json").write_text(json.dumps(data, indent=2) + "\n")
    lines = [
        "# AWS validation", "",
        f"Region: eu-north-1. Requested instance: Ubuntu 22.04 c6i.large ({data['market']}).",
        "The fixtures put Temporal SQLite and Agent Linux Space on retained root EBS and keep the independent oracle outside EC2.",
        "Agent Linux rows measure Space-backed workload recovery, not a Firecracker guest kill or restoration of a live process.",
        "SIGKILL rows target the workflow worker on EC2, not the EC2 hypervisor.", "",
        f"Full suite: {data['ci']}.", "",
        "| Mode | Adapter | P1 | P2 | P3 | P4 | P5 | P6 | Scored scenarios |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    if data.get("stop_start_followup"):
        lines[3:3] = ["Stop/start used separate persistent Spot capacity; CI ran only on one-time Spot."]
    for mode in MODES:
        for adapter in ADAPTERS:
            trials = [trial for trial in data["trials"] if trial["mode"] == mode and trial["adapter"] == adapter]
            checks = [check for trial in trials for check in trial.get("checks", [])]
            cells = []
            for prop in PropertyId:
                matches = [check["passed"] for check in checks if check["property_id"] == prop]
                cells.append(f"{sum(matches)}/{len(matches)}")
            lines.append("| " + " | ".join([mode, adapter, *cells, f"{sum(bool(t.get('checks')) for t in trials)}/5"]) + " |")
    lines += [
        "", "Ratios are passed/scored; 0/0 is unscored. See the JSON for scenario-level evidence.",
        "Agent Linux Space does not itself deduplicate external effects, serialize approvals, or memoize workflow stages.",
        "", f"Estimated spend: **${data['estimated_usd']:.4f}** (allocation-time estimate, not a billing statement).",
        "", "Post-teardown tag counts: " + (
            ", ".join(f"{name}={count}" for name, count in data["remaining"].items()) or "verification unavailable"
        ) + ".",
    ]
    if data.get("stop_start_blocker"):
        lines += ["", "Stop/start incomplete: " + data["stop_start_blocker"]]
    if data.get("error"):
        lines += ["", "Run interrupted: " + data["error"] + "."]
    if data.get("prior_experiment"):
        lines += ["", "The JSON also retains the separate initial experiment before SSH response-time calibration."]
    (ROOT / "docs/AWS_VALIDATION.md").write_text("\n".join(lines) + "\n")


def error_name(exc):
    from botocore.exceptions import ClientError

    return exc.response["Error"]["Code"] if isinstance(exc, ClientError) else type(exc).__name__


def main():
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agentlinux-bin", default=os.environ.get("AGENTLINUX_BIN"), type=Path, required=not os.environ.get("AGENTLINUX_BIN"))
    parser.add_argument("--log-dir", required=True, type=Path, help="Persistent local directory for private diagnostics")
    parser.add_argument("--market", choices=("on-demand", "spot", "persistent-spot"), default="on-demand")
    parser.add_argument("--on-demand-quota-blocked", action="store_true", help="Record a preceding on-demand quota refusal")
    parser.add_argument("--prior-spend", type=float, default=0, help="Add an earlier attempt's estimated spend")
    parser.add_argument("--prior-experiment", type=Path, help="Preserve an earlier calibration experiment in the output")
    parser.add_argument("--complete-stop-start", type=Path, help="Run only stop/start and append to completed one-time Spot evidence")
    args = parser.parse_args()
    preceding = None
    completed_stop_start = set()
    if args.complete_stop_start:
        if args.market != "persistent-spot" or args.prior_experiment or args.prior_spend:
            parser.error("--complete-stop-start requires persistent-spot and derives prior evidence and spend from its input")
        preceding = json.loads(args.complete_stop_start.read_text())
        if (preceding["market"] != "spot" or not preceding["remaining"] or any(preceding["remaining"].values())
                or (preceding["tool_timeout_s"], preceding["s2_injected_response_delay_s"])
                != (EFFECT_TIMEOUT, RESPONSE_LOSS_DELAY)):
            parser.error("preceding one-time Spot evidence must have matching timeouts and verified cleanup")
        completed_stop_start = {
            (trial["adapter"], trial["scenario"]) for trial in preceding["trials"]
            if trial["mode"] == "stop-start" and trial.get("checks")
        }
        if len(completed_stop_start) == len(ADAPTERS) * len(ScenarioId):
            parser.error("all stop/start trials already have scores")
    binary = args.agentlinux_bin.resolve(strict=True)
    if not os.access(binary, os.X_OK):
        parser.error("Agent Linux binary must be executable")
    logs = args.log_dir.resolve()
    logs.mkdir(parents=True, exist_ok=False, mode=0o700)
    if not {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"} <= os.environ.keys():
        parser.error("bind AWS credentials in the environment")
    ec2 = boto3.client("ec2", region_name=REGION)
    ssm = boto3.client("ssm", region_name=REGION)
    if any(inventory(ec2).values()):
        parser.error("pre-existing Project=stateproof resources detected; no resources were changed")
    run_id = uuid4().hex
    data = {
        "region": REGION, "instance_type": INSTANCE_TYPE, "market": args.market, "ci": "not run", "trials": [],
        "tool_timeout_s": EFFECT_TIMEOUT, "s2_injected_response_delay_s": RESPONSE_LOSS_DELAY,
    }
    if args.prior_experiment:
        data["prior_experiment"] = json.loads(args.prior_experiment.read_text())
    if args.market == "spot":
        data["stop_start_blocker"] = (
            "The on-demand launch was refused (VcpuLimitExceeded). " if args.on_demand_quota_blocked else ""
        ) + "One-time Spot cannot stop/start."
    start = monotonic()
    allocated = False
    failure = None
    try:
        with TemporaryDirectory(prefix="sp-aws-") as folder, ssh_identity(Path(folder)) as (key, env):
            scratch = Path(folder)
            instance_id = provision(ec2, ssm, f"stateproof-{run_id[:12]}", run_id, key, args.market)
            allocated = True
            remote = Remote(ec2, instance_id, scratch, env, logs)
            remote.ready()
            upload(remote, scratch, binary)
            setup = remote.command(
                'sudo cloud-init status --wait && sudo apt-get update -qq && '
                'sudo apt-get install -yqq python3-venv curl xz-utils && cd stateproof && '
                'AGENTLINUX_BIN="$PWD/agentlinux" bash scripts/run_full_suite.sh --setup-only',
                timeout=720, check=False,
            )
            (logs / "setup.log").write_text(setup.stdout + setup.stderr)
            if setup.returncode:
                raise RuntimeError("EC2 full-suite setup failed (see private setup.log)")
            print("EC2 dependency setup complete.", flush=True)
            if not preceding:
                suite = remote.command(
                    'cd stateproof && AGENTLINUX_BIN="$PWD/agentlinux" bash scripts/run_full_suite.sh --pytest-only',
                    timeout=1200, check=False,
                )
                (logs / "pytest.log").write_text(suite.stdout + suite.stderr)
                match = re.search(r"^FULL_SUITE: (\d+) passed, (\d+) failed, (\d+) errors, (\d+) skipped$", suite.stdout, re.M)
                if match:
                    data["ci"] = match.group(0).removeprefix("FULL_SUITE: ")
                print(f"EC2 full suite: {data['ci'] if suite.returncode == 0 else 'failed'}.", flush=True)
                if suite.returncode:
                    data["ci_error"] = "pytest or the zero-skip check failed (see private pytest.log)"
            modes = MODES[2:] if preceding else MODES[:2] if args.market == "spot" else MODES
            for mode in modes:
                for adapter in ADAPTERS:
                    for scenario in ScenarioId:
                        if (adapter, scenario.value) in completed_stop_start:
                            continue
                        try:
                            trial = remote.trial(adapter, scenario, mode, scratch)
                            print(f"{mode} {adapter} {scenario.value}: scored", flush=True)
                        except StopStartUnavailable:
                            raise
                        except (RuntimeError, subprocess.SubprocessError, OSError, ValueError) as exc:
                            trial = {"adapter": adapter, "scenario": scenario.value, "mode": mode, "error": error_name(exc)}
                            (logs / f"{mode}-{adapter}-{scenario.value}-error.log").write_text(
                                str(exc) + "\n" + str(getattr(exc, "stderr", "") or ""),
                            )
                            print(f"{mode} {adapter} {scenario.value}: unscored ({error_name(exc)})", flush=True)
                        data["trials"].append(trial)
    except BaseException as exc:
        failure = error_name(exc)
        data["error"] = failure
        (logs / "error.log").write_text(str(exc))
        print(f"AWS run interrupted: {failure}; proceeding to teardown.", flush=True)
    finally:
        cleanup_error = None
        try:
            data["remaining"] = cleanup(ec2, run_id)
        except BaseException as exc:
            data["remaining"] = {}
            cleanup_error = error_name(exc)
            (logs / "cleanup-error.log").write_text(str(exc))
            data["cleanup_error"] = cleanup_error
        hours = (monotonic() - start) / 3600
        data["elapsed_hours"] = round(hours, 4)
        # Use the same conservative on-demand upper estimate when running on Spot.
        data["estimated_usd"] = round(args.prior_spend + (
            hours * (0.11 + 0.005 + 0.10 * VOLUME_GIB / 730) if allocated else 0
        ), 4)
        if preceding:
            followup = {key: value for key, value in data.items() if key not in {"trials", "ci"}}
            earlier_followups = preceding.get("prior_stop_start_followups", [])
            if preceding.get("stop_start_followup"):
                earlier_followups = [*earlier_followups, preceding["stop_start_followup"]]
            data = {
                **{key: value for key, value in preceding.items() if key != "stop_start_blocker"},
                "trials": preceding["trials"] + data["trials"],
                "remaining": data["remaining"],
                "estimated_usd": round(preceding["estimated_usd"] + data["estimated_usd"], 4),
                "stop_start_followup": followup,
            }
            if earlier_followups:
                data["prior_stop_start_followups"] = earlier_followups
            if followup.get("error"):
                data["stop_start_blocker"] = f"Persistent Spot follow-up interrupted ({followup['error']})."
        write_results(data)
        print(f"Full suite: {data['ci']}. Post-teardown: {data['remaining']}. Estimated spend: ${data['estimated_usd']:.4f}.", flush=True)
    return int(bool(failure or cleanup_error or data.get("ci_error") or any(data["remaining"].values())
                    or any("error" in row for row in data["trials"])))


def interrupt(signum, _frame):
    raise KeyboardInterrupt(signal.Signals(signum).name)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    raise SystemExit(main())
