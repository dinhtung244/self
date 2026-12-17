import { pocConfig, resourceMetadata } from '../../../lib/mcp-poc.mjs';

export const dynamic = 'force-dynamic';
export function GET() {
  try {
    const config = pocConfig();
    if (!config) return Response.json({ error: 'Not found' }, { status: 404 });
    return Response.json(resourceMetadata(config), { headers: { 'Cache-Control': 'no-store' } });
  } catch { return Response.json({ error: 'MCP configuration incomplete' }, { status: 503 }); }
}
