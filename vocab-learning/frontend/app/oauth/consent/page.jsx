'use client';
import { useEffect, useState } from 'react';
import { createClient } from '@supabase/supabase-js';

const enabled = process.env.NEXT_PUBLIC_MCP_POC_ENABLED === 'true';
const sb = enabled && process.env.NEXT_PUBLIC_SUPABASE_URL && process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY
  ? createClient(process.env.NEXT_PUBLIC_SUPABASE_URL, process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY) : null;

export default function Consent() {
  const [id, setId] = useState(''), [session, setSession] = useState(null), [details, setDetails] = useState(null);
  const [email, setEmail] = useState(''), [password, setPassword] = useState('');
  const [error, setError] = useState(''), [busy, setBusy] = useState(false);
  useEffect(() => {
    setId(new URLSearchParams(window.location.search).get('authorization_id') || '');
    if (!sb) return;
    sb.auth.getSession().then(({ data }) => setSession(data.session));
    const { data } = sb.auth.onAuthStateChange((_event, value) => setSession(value));
    return () => data.subscription.unsubscribe();
  }, []);
  useEffect(() => {
    if (!sb || !session || !id) return;
    let active = true;
    setDetails(null); setError('');
    sb.auth.oauth.getAuthorizationDetails(id).then(({ data, error }) => {
      if (!active) return;
      if (error) setError('Không đọc được yêu cầu OAuth. Kiểm tra OAuth Server hoặc bắt đầu kết nối lại từ ChatGPT.');
      else if (data?.redirect_url) {
        // Supabase may return a completed authorization for a previously approved client.
        const target = new URL(data.redirect_url);
        if (target.protocol !== 'https:') setError('Callback OAuth phải dùng HTTPS.');
        else window.location.assign(target.href);
      }
      else setDetails(data);
    }).catch(() => { if (active) setError('Không kết nối được Supabase Auth.'); });
    return () => { active = false; };
  }, [session, id]);
  async function decide(approve) {
    setBusy(true); setError('');
    try {
      const { data, error } = await (approve ? sb.auth.oauth.approveAuthorization(id, { skipBrowserRedirect: true }) : sb.auth.oauth.denyAuthorization(id, { skipBrowserRedirect: true }));
      if (error || !data?.redirect_url) throw new Error();
      const target = new URL(data.redirect_url);
      const registered = new URL(details.redirect_uri);
      // Do not navigate to a client-provided URL; only the URI returned for the validated authorization.
      if (target.protocol !== 'https:' || target.origin !== registered.origin || target.pathname !== registered.pathname) throw new Error();
      window.location.assign(target.href);
    } catch { setError('Không hoàn tất được yêu cầu. Hãy thử kết nối lại từ ChatGPT.'); setBusy(false); }
  }
  if (!sb) return <main className="login"><h1>Kết nối MCP chưa được bật</h1><a href="/">Về Vocab Studio</a></main>;
  return <main className="login"><h1>Kết nối Vocab Studio</h1>
    {!id ? <p>Thiếu yêu cầu OAuth. Hãy bắt đầu từ Add custom MCP server trong ChatGPT.</p> : !session ? <form onSubmit={async e => {
      e.preventDefault(); setBusy(true); setError('');
      try { const { error } = await sb.auth.signInWithPassword({ email, password }); if (error) setError('Đăng nhập không thành công.'); }
      catch { setError('Không kết nối được Auth.'); } finally { setBusy(false); }
    }}><p>Đăng nhập tài khoản Vocab Studio của bạn.</p><label>Email<input type="email" required value={email} onChange={e => setEmail(e.target.value)}/></label><label>Mật khẩu<input type="password" required value={password} onChange={e => setPassword(e.target.value)}/></label><button disabled={busy}>Đăng nhập</button></form> : details ? <>
      <p>Tài khoản: {session.user.email}</p><p>Ứng dụng yêu cầu: <strong>{details.client?.name || details.client?.id || 'OAuth client'}</strong></p>
      <p>Callback đã đăng ký: {details.redirect_uri}</p><p>Scopes OAuth: {details.scope || '(không có)'}</p>
      <p>POC chỉ cho client và chủ tài khoản đã cấu hình đọc các ảnh được gửi vào hàng chờ MCP và ghi bản nháp. Không cho xác nhận lưu từ, xóa từ hoặc sửa tiến độ.</p>
      <p>Nội dung ảnh và kết quả sẽ được chia sẻ với ứng dụng bạn đang kết nối. Bạn vẫn duyệt bản nháp trên website trước khi lưu.</p>
      <div className="toolbar"><button disabled={busy} onClick={() => decide(true)}>Cho phép kết nối</button><button className="secondary" disabled={busy} onClick={() => decide(false)}>Từ chối</button></div>
    </> : !error && <p>Đang kiểm tra yêu cầu…</p>}
    {error && <p className="error" role="alert">{error}</p>}
  </main>;
}
