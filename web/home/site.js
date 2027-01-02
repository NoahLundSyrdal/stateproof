'use strict';
const byId = id => document.getElementById(id);
const agent = byId('agent');
const output = byId('command');
const copy = byId('copy');
const label = copy.querySelector('span');
const message = byId('error');
const presets = {python: 'python3 agent.py', node: 'node agent.js'};
const download = 'curl -fsSLO https://noahlundsyrdal.github.io/stateproof/stateproof.pyz &&\n';
let copiedTimer;

// Parse literal arguments only. Never paste raw input, substitutions or shell operators.
function argumentsFor(text) {
  const args = [];
  let word = '', quote = '', active = false, escape = false;
  for (const ch of text) {
    if (escape) {
      word += ch;
      escape = false;
    } else if (ch === '\\' && quote !== "'") {
      escape = true;
    } else if (quote) {
      if (ch === quote) quote = '';
      else word += ch;
    } else if (ch === "'" || ch === '"') {
      quote = ch;
    } else if (/\s/.test(ch)) {
      if (active) args.push(word);
      active = false;
      word = '';
      continue;
    } else if ('|&;<>()$`'.includes(ch)) {
      throw Error('Use a single command with literal arguments. Shell expressions are unsupported.');
    } else {
      word += ch;
    }
    active = true;
  }
  if (quote || escape) throw Error('Finish the quoted or escaped argument.');
  if (active) args.push(word);
  const binary = args[0]?.split('/').pop();
  const script = args[1] || '';
  const python = /^python[0-9.]*$/.test(binary) &&
    (script.endsWith('.py') || (script === '-m' && args[2]));
  const node = /^node(js)?$/.test(binary) && /\.(mjs|js|cjs)$/.test(script);
  if (!(python || node) || (script.startsWith('-') && script !== '-m')) {
    throw Error('Use python3 file.py, python3 -m module or node file.js, followed by any arguments.');
  }
  return args;
}

function shellArg(arg) {
  return /^[a-zA-Z0-9_./,:=@+-]+$/.test(arg) ? arg : "'" + arg.replaceAll("'", "'\\''") + "'";
}

function render() {
  clearTimeout(copiedTimer);
  const installed = byId('installed').checked;
  const list = byId('discover').checked;
  byId('dedupe').disabled = byId('write').disabled = list;
  byId('after').hidden = list;
  byId('inventory').hidden = !list;
  label.textContent = list ? 'Copy discovery command' : installed ? 'Copy test command' : 'Copy test commands';
  for (const key in presets) {
    byId(key).setAttribute('aria-pressed', String(key === (/^(.*\/)?node(js)?\s/.test(agent.value.trim()) ? 'node' : 'python')));
  }
  try {
    const args = argumentsFor(agent.value);
    const write = byId('write');
    if (!list && !write.validity.valid) throw Error('Choose a write number from 1 to 999.');
    const parts = [installed ? 'stateproof' : 'python3 stateproof.pyz', list ? 'watch --discover' : 'watch --auto --ci'];
    if (!list && write.valueAsNumber !== 1) parts.push('--crash-on', String(write.valueAsNumber));
    if (byId('responses').checked) parts.push('--responses responses.json');
    if (!list && byId('dedupe').checked) parts.push('--dedupe-header Idempotency-Key');
    output.textContent = (installed ? '' : download) + [...parts, '--', ...args.map(shellArg)].join(' ');
    message.hidden = true;
    message.textContent = '';
    copy.disabled = false;
  } catch (err) {
    message.hidden = false;
    message.textContent = err.message;
    output.textContent = '';
    copy.disabled = true;
  }
}

for (const key in presets) {
  byId(key).onclick = () => {
    agent.value = presets[key];
    render();
    agent.select();
  };
}
document.querySelector('.builder').addEventListener('input', render);
copy.onclick = async () => {
  try {
    await navigator.clipboard.writeText(output.textContent);
    label.textContent = 'Copied';
    copiedTimer = setTimeout(render, 2800);
  } catch {
    const range = document.createRange();
    range.selectNodeContents(output);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    label.textContent = 'Selected — copy manually';
  }
};
function compare() {
  const fixed = byId('honor').checked;
  byId('example').classList.toggle('fixed', fixed);
  byId('retry').textContent = fixed ? 'Receipt reused' : 'Order saved again';
  byId('total').textContent = fixed ? '1 order' : '2 orders';
  byId('finding').textContent = fixed
    ? 'The agent sent the same key twice. The API returned the first receipt on retry.'
    : 'The restarted agent exited normally, but its retry created a second order.';
  byId('report').href = fixed ? './reports/deduplicated/' : './reports/duplicate/';
  byId('report').textContent = fixed ? 'View passing report →' : 'View failed report →';
}
byId('honor').onchange = compare;
render();
compare();
