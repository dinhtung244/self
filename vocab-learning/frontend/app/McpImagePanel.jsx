'use client';
import { useEffect, useState } from 'react';

export default function McpImagePanel({ setId, api, compress, documents, onDocuments }) {
  const [files, setFiles] = useState([]), [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(''), [error, setError] = useState('');
  const waiting = documents.filter(d => d.status === 'mcp_pending');
  useEffect(() => {
    if (!waiting.length) return;
    let disposed = false;
    const timer = setInterval(async () => {
      try {
        const docs = await api('/sets/' + setId + '/extractions');
        if (!disposed) onDocuments(docs);
      } catch { /* Keep current data; manual refresh remains available. */ }
    }, 5000);
    return () => { disposed = true; clearInterval(timer); };
  }, [api, setId, waiting.length, onDocuments]);
  async function upload() {
    setBusy(true); setMessage(''); setError('');
    try {
      for (const file of files) {
        const form = new FormData(); form.append('file', await compress(file));
        await api('/sets/' + setId + '/mcp-images', 'POST', form);
        setFiles(current => current.filter(item => item !== file));
      }
      setFiles([]);
      setMessage('Ảnh đã vào hàng chờ. Mở ChatGPT với plugin Vocab Studio và yêu cầu xử lý ảnh đang chờ. Bản nháp sẽ hiện ở danh sách ảnh bên dưới.');
    } catch (e) { setError(e.message); }
    finally {
      try { onDocuments(await api('/sets/' + setId + '/extractions')); } catch {}
      setBusy(false);
    }
  }
  return <details className="panel"><summary>Thử nghiệm: xử lý ảnh bằng ChatGPT qua MCP</summary>
    <p>Upload ảnh ở đây một lần. Sau đó mở ChatGPT để bắt đầu xử lý; kết quả tự trở về bản nháp, không cần nhập JSON. Luồng này không gọi Gemini, OpenRouter hoặc API tra từ điển.</p>
    <input type="file" multiple accept="image/jpeg,image/png,image/webp" disabled={busy} onChange={e => setFiles(Array.from(e.target.files || []))}/>
    <div className="toolbar"><button disabled={busy || !files.length} onClick={upload}>{busy ? 'Đang gửi ảnh…' : 'Gửi ảnh vào hàng chờ ChatGPT'}</button>
      <button className="secondary" disabled={busy} onClick={async () => { try { onDocuments(await api('/sets/' + setId + '/extractions')); } catch(e) { setError(e.message); } }}>Tải lại bản nháp</button></div>
    {!!waiting.length && <p role="status">{waiting.length} ảnh đang chờ ChatGPT. Tự kiểm tra kết quả mỗi 5 giây khi bạn ở trang này.</p>}
    <p>Trong ChatGPT, chọn plugin Vocab Studio rồi gửi:</p>
    <blockquote>Đọc các ảnh đang chờ trong Vocab Studio bằng get_pending_image, trích từ và nghĩa tiếng Việt theo từng nghĩa. Chỗ không rõ để null và đánh dấu cần kiểm tra. Lưu kết quả bằng save_image_draft để tôi duyệt trên website. Không gọi provider AI khác.</blockquote>
    {message && <p className="notice" role="status">{message}</p>}{error && <p className="error" role="alert">{error}</p>}
  </details>;
}
