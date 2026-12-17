import { handleMcp } from '../../../lib/mcp-poc.mjs';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 60;
export { handleMcp as GET, handleMcp as POST, handleMcp as DELETE };
