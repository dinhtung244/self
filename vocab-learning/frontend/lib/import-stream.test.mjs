import test from 'node:test';
import assert from 'node:assert/strict';
import {mergeStreamRows,readImportStream} from './import-stream.mjs';

test('enrichment preserves user edits and deleted rows, appending new words',()=>{
 const local=[{_row_id:'1',word:'hello',ipa:'mine',example:'mine',example_source:null,_dirty:{ipa:true,example:true}},{_row_id:'2',_removed:true}];
 const incoming=[{_row_id:'1',word:'hello',ipa:'/remote/',example:'Remote.',example_source:{method:'automatic'}},{_row_id:'2',word:'deleted'},{_row_id:'3',word:'new'}];
 const out=mergeStreamRows(local,incoming);
 assert.equal(out[0].ipa,'mine');assert.equal(out[0].example,'mine');assert.equal(out[0].example_source,null);
 assert.equal(out[1]._removed,true);assert.equal(out[2].word,'new');
 assert.equal(mergeStreamRows(out,incoming).length,3);
});
test('changing word context prevents stale enrichment',()=>{
 const out=mergeStreamRows([{_row_id:'1',word:'different',ipa:'',example:'',_dirty:{word:true}}],[{_row_id:'1',word:'old',ipa:'/old/',example:'Old.',example_source:{}}]);
 assert.equal(out[0].word,'different');assert.equal(out[0].example,'');assert.equal(out[0].ipa,'');assert.equal(out[0].example_lookup.status,'changed');
});
test('reads arbitrarily split UTF-8 events',async()=>{
 const bytes=new TextEncoder().encode('{"type":"rows","word":"từ"}\n{"type":"done"}\n');
 const response=new Response(new ReadableStream({start(c){for(const b of bytes)c.enqueue(new Uint8Array([b]));c.close();}}));
 const events=[];await readImportStream(response,e=>events.push(e));assert.equal(events[0].word,'từ');assert.equal(events.length,2);
});
test('missing final event is reported without discarding received rows',async()=>{
 const events=[];await assert.rejects(readImportStream(new Response('{"type":"rows"}\n'),e=>events.push(e)),/Kết nối bị ngắt/);assert.equal(events.length,1);
});
