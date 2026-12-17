import { test } from 'node:test';
import assert from 'node:assert/strict';
import { generateKeyPair, SignJWT } from 'jose';
import { authenticate, backendClient, createImageHandler, imageTools, pocConfig, resourceMetadata } from './mcp-poc.mjs';

const userId = '11111111-1111-4111-8111-111111111111';
const docId = '22222222-2222-4222-8222-222222222222';
const config = { resource: 'https://example.com/api/mcp', origin: 'https://example.com',
  issuer: 'https://auth.example.com/auth/v1', userId, clientId: 'test-client',
  backend: 'https://api.example.com', secret: 'test-secret-'.repeat(4) };
const keys = await generateKeyPair('ES256');
async function token(overrides = {}, audience = config.resource) {
  return new SignJWT({ role: 'authenticated', client_id: config.clientId, ...overrides })
    .setProtectedHeader({ alg: 'ES256' }).setIssuer(config.issuer).setSubject(overrides.sub || userId)
    .setAudience(audience).setIssuedAt().setExpirationTime('5m').sign(keys.privateKey);
}

test('accepts only signed resource-bound tokens for configured owner/client', async () => {
  assert.equal(await authenticate(await token(), config, keys.publicKey), userId);
  await assert.rejects(authenticate(await token({}, 'authenticated'), config, keys.publicKey));
  await assert.rejects(authenticate(await token({ client_id: 'foreign-client' }), config, keys.publicKey));
  await assert.rejects(authenticate(await token({ sub: docId }), config, keys.publicKey));
  await assert.rejects(authenticate(await token({ role: 'service_role' }), config, keys.publicKey));
});
test('rejects expired credentials, unsigned tokens and another signing key', async () => {
  const expired = await new SignJWT({ client_id: config.clientId, role: 'authenticated' })
    .setProtectedHeader({ alg: 'ES256' }).setIssuer(config.issuer).setSubject(userId)
    .setAudience(config.resource).setIssuedAt(1).setExpirationTime(2).sign(keys.privateKey);
  await assert.rejects(authenticate(expired, config, keys.publicKey));
  await assert.rejects(authenticate('not-a-token', config, keys.publicKey));
  const other = await generateKeyPair('ES256');
  await assert.rejects(authenticate(await token(), config, other.publicKey));
});
test('disabled by default and refuses non-HTTPS production URLs', () => {
  assert.equal(pocConfig({}), null);
  assert.throws(() => pocConfig({ MCP_POC_ENABLED: 'true', MCP_SERVER_URL: 'http://localhost:43127/api/mcp', NODE_ENV: 'production',
    NEXT_PUBLIC_SUPABASE_URL: config.issuer, MCP_BACKEND_URL: config.backend }));
  assert.equal(resourceMetadata(config).resource, config.resource);
});
test('bridge authenticates delegation, does not forward user OAuth token, does not follow redirects', async () => {
  let seen;
  const call = backendClient(config, userId, async (url, options) => { seen = { url, options }; return Response.json({ ok: true }); });
  await call('/api/v1/mcp-poc/images/' + docId + '/draft', 'PUT', { items: [] });
  assert.equal(seen.options.redirect, 'error');
  assert.equal(seen.options.headers['x-vocab-user'], userId);
  assert.match(seen.options.headers['x-vocab-signature'], /^[a-f0-9]{64}$/);
  assert.equal(seen.options.headers.Authorization, undefined);
});
test('image returned as image content, not just URL or filename', async () => {
  const tools = imageTools(async () => ({ document_id: docId, data: 'aW1hZ2U=', mimeType: 'image/jpeg' }));
  const result = await tools.image({ document_id: docId });
  assert.deepEqual(result.content[1], { type: 'image', data: 'aW1hZ2U=', mimeType: 'image/jpeg' });
});

async function rpc(handler, method, params, id = 1) {
  const response = await handler(new Request(config.resource, { method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-11-25' },
    body: JSON.stringify({ jsonrpc: '2.0', id, method, params }) }));
  const text = await response.text();
  if (response.headers.get('content-type')?.includes('text/event-stream')) {
    const events = text.split('\n').filter(line => line.startsWith('data: ')).map(line => JSON.parse(line.slice(6)));
    return events.find(event => event.id === id);
  }
  return JSON.parse(text);
}
test('real stateless Streamable HTTP exposes only three POC tools and validates writes', async () => {
  const calls = [];
  const handler = createImageHandler(async (...args) => {
    calls.push(args);
    if (args[0].endsWith(docId)) return { document_id: docId, data: 'aW1hZ2U=', mimeType: 'image/jpeg' };
    return { status: 'extracted' };
  });
  const init = await rpc(handler, 'initialize', { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'test', version: '1' } });
  assert.ok(init.result, JSON.stringify(init));
  const listed = await rpc(handler, 'tools/list', {});
  assert.deepEqual(listed.result.tools.map(t => t.name), ['list_pending_images','get_pending_image','save_image_draft']);
  const invalid = await rpc(handler, 'tools/call', { name: 'save_image_draft', arguments: { document_id: docId, items: [], user_id: userId } });
  assert.ok(invalid.error || invalid.result?.isError);
  assert.equal(calls.length, 0);
  const read = await rpc(handler, 'tools/call', { name: 'list_pending_images', arguments: {} });
  assert.ok(read.result, JSON.stringify(read));
  assert.equal(calls.length, 1);
  const image = await rpc(handler, 'tools/call', { name: 'get_pending_image', arguments: { document_id: docId } });
  assert.equal(image.result.content[1].type, 'image');
  assert.equal(image.result.content[1].data, 'aW1hZ2U=');
  const items = [{ word: 'therapy', meaning_vi: 'trị liệu', part_of_speech: 'noun',
    ipa: null, example: null, note: null, needs_review: false, review_reason: null }];
  const saved = await rpc(handler, 'tools/call', { name: 'save_image_draft', arguments: { document_id: docId, items } });
  assert.ok(saved.result && !saved.result.isError, JSON.stringify(saved));
  assert.equal(calls.at(-1)[1], 'PUT');
  assert.deepEqual(calls.at(-1)[2], { items });
});
