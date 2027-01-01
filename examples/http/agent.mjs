// An ordinary HTTP client. Each retry uses the same logical ticket ID.
const api = process.env.TICKETS_URL
if (new URL(api).hostname !== '127.0.0.1') throw new Error('Use a local test service')

const response = await fetch(api + '/v1/tickets?team=customers', {
  method: 'POST',
  headers: {'Content-Type': 'application/json', 'X-Operation-ID': 'ticket-42'},
  body: JSON.stringify({title: 'Update shipping address'})
})
if (!response.ok || !(await response.json()).id) throw new Error('Missing receipt')
