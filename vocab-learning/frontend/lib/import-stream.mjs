// Merge enrichment without overwriting edits, removed rows, or a changed word context.
export function mergeStreamRows(current, incoming) {
  const result = [...current];
  const indices = new Map(result.map((row, index) => [row._row_id, index]));
  for (const row of incoming) {
    const index = indices.get(row._row_id);
    if (index === undefined) {
      indices.set(row._row_id, result.length);
      result.push(row);
      continue;
    }
    const local = result[index];
    if (local._removed) continue;
    const dirty = local._dirty || {};
    const changedContext = ['word', 'meaning_vi', 'part_of_speech'].some(key => dirty[key]);
    const next = {...local, ...row, _dirty: dirty};
    for (const key of Object.keys(dirty)) if (dirty[key]) next[key] = local[key];
    if (dirty.ipa || changedContext) {
      next.ipa = local.ipa;
      next.ipa_lookup = changedContext ? {status: 'changed'} : local.ipa_lookup;
    }
    if (dirty.example || changedContext) {
      next.example = local.example;
      next.example_source = local.example_source;
      next.example_lookup = changedContext ? {status: 'changed', candidates: []} : local.example_lookup;
    }
    if (changedContext) next.part_of_speech_source = local.part_of_speech_source;
    result[index] = next;
  }
  return result;
}

export async function readImportStream(response, onEvent) {
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Error(typeof error.detail === 'string' ? error.detail : `API trả HTTP ${response.status}`);
  }
  if (!response.body) throw Error('Trình duyệt chưa hỗ trợ đọc kết quả từng phần.');
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = '', completed = false;
  const consume = async line => {
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (event.type === 'done') completed = true;
    await onEvent(event);
  };
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, {stream: true});
      let newline;
      while ((newline = buffer.indexOf('\n')) >= 0) {
        await consume(buffer.slice(0, newline));
        buffer = buffer.slice(newline + 1);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) await consume(buffer);
    if (!completed) throw Error('Kết nối bị ngắt. Các từ đã hiện vẫn được giữ; hãy kiểm tra trạng thái ảnh trước khi lưu.');
  } finally { await reader.cancel().catch(() => {}); }
}
