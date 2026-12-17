// Read-only preflight; never accepts or prints OAuth tokens or secrets.
const endpoint = new URL(process.argv[2] || 'https://www.tungdinh244.site/api/mcp');
if (endpoint.protocol !== 'https:' || endpoint.username || endpoint.password || endpoint.search || endpoint.hash) throw new Error('Use the public HTTPS MCP URL without credentials.');
const discovery = new URL('/.well-known/oauth-protected-resource', endpoint);
for (const [name, url, init] of [
  ['protected-resource metadata', discovery, {}],
  ['unauthenticated MCP challenge', endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'vocab-preflight', version: '1' } } }) }],
]) {
  try {
    const response = await fetch(url, { ...init, redirect: 'error', signal: AbortSignal.timeout(15000) });
    console.log(JSON.stringify({ check: name, status: response.status,
      ...(name.includes('challenge') ? { challengePresent: !!response.headers.get('www-authenticate') } : {}) }));
    if (name.includes('metadata') && response.ok) {
      const data = await response.json();
      console.log(JSON.stringify({ resourceMatches: data.resource === endpoint.href, authorizationServerCount: data.authorization_servers?.length || 0 }));
    }
  } catch { console.log(JSON.stringify({ check: name, error: 'network_or_redirect_error' })); }
}
