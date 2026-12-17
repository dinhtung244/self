'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const state = {productPage: 1, adPage: 1, selected: null, productRequest: 0, adRequest: 0};
  let productController, adController;
  const fmt = value => value == null ? 'Chưa có dữ liệu' : new Intl.NumberFormat('vi-VN').format(value);
  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }
  function safeURL(value) {
    try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : null; }
    catch (_) { return null; }
  }
  function mediaURL(value) {
    const url = safeURL(value);
    if (!url || new URL(url).protocol !== 'https:') return null;
    const host = new URL(url).hostname;
    return ['fbcdn.net', 'fbsbx.com', 'ibyteimg.com', 'byteimg.com', 'tiktokcdn.com'].some(domain => host === domain || host.endsWith('.' + domain)) ? url : null;
  }
  function link(label, value) {
    const url = safeURL(value);
    if (!url) return null;
    const a = node('a', 'r-link', label); a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; return a;
  }
  function addLink(parent, label, value) { const a = link(label, value); if (a) parent.append(a); }
  function error(message = '') { $('r-error').textContent = message; $('r-error').hidden = !message; }
  async function get(url, signal) {
    const response = await fetch(url, {signal, credentials: 'same-origin'});
    const data = await response.json();
    if (!response.ok) {
      if (response.status === 401) throw new Error('Phiên đăng nhập chưa hợp lệ. Vui lòng tải lại trang và đăng nhập.');
      throw new Error(typeof data.detail === 'string' ? data.detail : data.detail?.message || 'Không đọc được dữ liệu. Vui lòng kiểm tra cấu hình hoặc thử lại.');
    }
    return data;
  }
  function pager(target, data, load) {
    target.replaceChildren();
    if (!data.total) return;
    const previous = node('button', '', '← Trước'); previous.type = 'button'; previous.disabled = data.page <= 1;
    previous.addEventListener('click', () => load(data.page - 1));
    const next = node('button', '', 'Tiếp →'); next.type = 'button'; next.disabled = data.page >= data.total_pages;
    next.addEventListener('click', () => load(data.page + 1));
    target.append(previous, node('span', '', `Trang ${data.page}/${Math.max(1, data.total_pages)}`), next);
  }
  function image(url, alt) {
    const src = mediaURL(url);
    if (!src) return node('p', 'r-media-note', 'Không có ảnh xem trước.');
    const img = node('img'); img.src = src; img.alt = alt; img.loading = 'lazy'; img.referrerPolicy = 'no-referrer';
    img.addEventListener('error', () => img.replaceWith(node('p', 'r-media-note', 'Ảnh không tải được hoặc URL đã hết hạn.')), {once: true});
    return img;
  }
  function clearSelection() {
    adController?.abort(); state.adRequest++; state.selected = null;
    $('r-ads-title').textContent = 'Chọn một sản phẩm để xem';
    $('r-ad-status').textContent = 'Ứng viên được xếp trong từng phương pháp; điểm V8 và V11 không so sánh trực tiếp.';
    $('r-ads').replaceChildren(node('div', 'empty', 'Chọn một listing để xem quảng cáo ứng viên.'));
    $('r-ads-pager').replaceChildren();
    $('r-ads').setAttribute('aria-busy', 'false');
  }
  async function loadProducts(page = 1) {
    productController?.abort(); productController = new AbortController();
    const request = ++state.productRequest;
    error(); clearSelection(); state.productPage = page;
    $('r-products').replaceChildren(); $('r-products-pager').replaceChildren();
    $('r-products').setAttribute('aria-busy', 'true'); $('r-product-status').textContent = 'Đang tải listing…';
    const params = new URLSearchParams(new FormData($('r-filters')));
    for (const key of ['min_price', 'max_price', 'min_sold', 'max_sold', 'has_ads']) if (!params.get(key)) params.delete(key);
    params.set('page', String(page)); params.set('page_size', '20');
    try {
      const data = await get('/api/research/products?' + params, productController.signal);
      if (request !== state.productRequest) return;
      $('r-product-status').textContent = `${fmt(data.total)} listing · Dữ liệu đã thu thập`;
      if (!data.items.length) $('r-products').append(node('p', 'r-inline-empty', 'Không tìm thấy listing theo tiêu chí này.'));
      for (const product of data.items) {
        const card = node('article', 'r-product'); card.dataset.productId = product.product_id;
        const choose = node('button', 'r-select'); choose.type = 'button'; choose.setAttribute('aria-pressed', 'false');
        const info = node('span', 'r-product-info'); info.append(node('strong', '', product.title));
        info.append(node('span', 'r-price', product.price_vnd == null ? 'Chưa có giá' : `${fmt(product.price_vnd)} ${product.currency || ''}`));
        info.append(node('span', 'r-meta', `Đã bán: ${fmt(product.sold_count)} · Rating: ${product.rating ?? '—'}`));
        info.append(node('span', 'r-meta', `Shop: ${product.shop_name || 'Chưa có dữ liệu'}`));
        if (product.classification) info.append(node('span','r-meta',`${product.classification.status} · ${product.classification.verified ? 'Đã duyệt' : 'Nhãn ứng viên'}`));
        info.append(node('span', 'r-candidates', `${fmt(product.candidate_ad_count)} quảng cáo ứng viên${product.cluster_count ? '' : ' · Chưa có cluster'}`));
        choose.append(image(product.image_url, ''), info);
        choose.addEventListener('click', () => {
          state.selected = product;
          document.querySelectorAll('.r-product').forEach(el => {
            const selected = el === card; el.classList.toggle('selected', selected); el.querySelector('button').setAttribute('aria-pressed', String(selected));
          });
          loadAds(1);
        });
        card.append(choose); addLink(card, 'Mở sản phẩm TikTok ↗', product.product_url); $('r-products').append(card);
      }
      pager($('r-products-pager'), data, loadProducts);
    } catch (e) { if (e.name !== 'AbortError' && request === state.productRequest) {error(e.message); $('r-product-status').textContent = 'Chưa tải được dữ liệu listing.';} }
    finally { if (request === state.productRequest) $('r-products').setAttribute('aria-busy', 'false'); }
  }
  function date(value) {
    return typeof value === 'number' && value > 0 ? new Date(value * 1000).toLocaleDateString('vi-VN', {timeZone: 'Asia/Ho_Chi_Minh'}) : 'Chưa có dữ liệu';
  }
  function media(parent, assets) {
    const valid = assets.filter(asset => mediaURL(asset.url));
    if (!valid.length) {parent.append(node('p', 'r-media-note', 'Không có media xem trước phù hợp.')); return;}
    // Keep previews compact. Remaining content is available at the original ad.
    const video = valid.find(asset => asset.kind === 'video');
    const photo = valid.find(asset => asset.kind === 'image');
    if (video) {
      const v = node('video'); v.controls = true; v.preload = 'none'; v.playsInline = true; v.src = mediaURL(video.url);
      if (photo) v.poster = mediaURL(photo.url);
      v.addEventListener('error', () => v.replaceWith(node('p', 'r-media-note', 'Video không phát được hoặc URL đã hết hạn. Mở quảng cáo gốc để xem.')), {once: true});
      parent.append(v);
    } else if (photo) parent.append(image(photo.url, 'Ảnh quảng cáo'));
  }
  function renderAd(ad) {
    const card = node('article', 'r-ad');
    const head = node('div', 'r-ad-head'); const identity = node('div');
    identity.append(node('h3', 'r-page-name', ad.page_info?.name || 'Chưa có tên fanpage'));
    identity.append(node('span', 'r-meta', `Bắt đầu: ${date(ad.start_date)} · ${ad.active === true ? 'Đang hoạt động tại lần thu thập' : ad.active === false ? 'Không hoạt động tại lần thu thập' : 'Chưa có trạng thái'}`));
    head.append(identity, node('span', 'r-score', ad.retrieval_score == null && ad.semantic_score == null ? 'Chưa có điểm' : `${ad.retrieval_method || 'legacy'} · ${ad.retrieval_score ?? ad.semantic_score}`));
    const body = node('div', 'r-ad-body'); const evidence = ad.evidence || {};
    const matched = evidence.matched_creative;
    if (evidence.semantic_evidence_text || matched) {
      const box = node('div', 'r-evidence');
      box.append(node('h3', '', matched ? `Thẻ sản phẩm dùng làm bằng chứng matching · thẻ ${evidence.matched_creative_index + 1}` : 'Nội dung dùng làm bằng chứng matching'));
      if (matched?.title) box.append(node('p', '', matched.title));
      box.append(node('p', '', evidence.semantic_evidence_text || matched?.body || ''));
      if (matched) {
        const preview = node('div', 'r-media');
        // Never substitute another carousel card/main-ad video for the matched product card.
        if (matched.image) preview.append(image(matched.image, matched.title || 'Thẻ sản phẩm matching'));
        else preview.append(node('p', 'r-media-note', 'Thẻ matching không có ảnh xem trước.'));
        box.append(preview);
      }
      addLink(box, 'Landing page của bằng chứng ↗', evidence.evidence_link_url || matched?.linkUrl);
      body.append(box);
    }
    const details = node('details'); details.open = !matched;
    details.append(node('summary', '', matched ? 'Nội dung chung của quảng cáo (có thể chứa nhiều sản phẩm)' : 'Nội dung quảng cáo'));
    details.append(node('p', 'r-ad-text', ad.text || ad.title || 'Chưa có nội dung quảng cáo.')); body.append(details);
    body.append(node('span', 'r-meta', `Ad ID: ${ad.ad_id} · Fuzzy: ${ad.fuzzy_score == null ? '—' : ad.fuzzy_score.toFixed(2)}`));
    card.append(head, body);
    if (!matched) {
      const preview = node('div', 'r-media'); media(preview, ad.media || []); card.append(preview);
      if ((ad.creatives || []).length > 1) preview.prepend(node('p', 'r-media-note', 'Quảng cáo chứa nhiều thẻ sản phẩm. Preview chung không xác nhận đúng sản phẩm TikTok.'));
    }
    const links = node('div', 'r-ad-links');
    addLink(links, 'Mở Facebook Ads Library ↗', ad.source_url);
    addLink(links, 'Fanpage ↗', ad.page_info?.url);
    if (!matched) addLink(links, 'Landing page ↗', ad.link_url);
    card.append(links); return card;
  }
  async function loadAds(page) {
    if (!state.selected) return;
    adController?.abort(); adController = new AbortController(); const request = ++state.adRequest;
    const product = state.selected; state.adPage = page;
    $('r-ads-title').textContent = product.title; $('r-ad-status').textContent = 'Đang tải quảng cáo ứng viên…';
    $('r-ads').setAttribute('aria-busy', 'true'); $('r-ads').replaceChildren(); $('r-ads-pager').replaceChildren(); error();
    try {
      const data = await get(`/api/research/products/${encodeURIComponent(product.product_id)}/ads?page=${page}&page_size=10`, adController.signal);
      if (request !== state.adRequest) return;
      $('r-ad-status').textContent = `${fmt(data.total)} quảng cáo ứng viên · Xếp riêng theo phương pháp V8/V11 · Chưa xác minh cùng thương hiệu/model/SKU`;
      if (!data.items.length) $('r-ads').append(node('div', 'empty', data.clusters.length ? 'Cluster của listing này chưa có quảng cáo ứng viên trong dữ liệu đã thu thập.' : 'Listing này chưa thuộc cluster. Chưa có quảng cáo ứng viên để hiển thị.'));
      for (const ad of data.items) $('r-ads').append(renderAd(ad));
      pager($('r-ads-pager'), data, loadAds);
    } catch (e) { if (e.name !== 'AbortError' && request === state.adRequest) {error(e.message); $('r-ad-status').textContent = 'Chưa tải được quảng cáo.';} }
    finally { if (request === state.adRequest) $('r-ads').setAttribute('aria-busy', 'false'); }
  }
  $('r-filters').addEventListener('submit', event => {event.preventDefault(); loadProducts(1);});
  $('r-category').addEventListener('change', () => loadProducts(1));
  async function start() {
    try {
      const data = await get('/api/research/categories');
      const names = new Map(data.items.map(item => [item.category_id, `${item.name} (${fmt(item.product_count)})`]));
      for (const option of $('r-category').options) if (names.has(option.value)) option.textContent = names.get(option.value);
      await loadProducts(1);
    } catch (e) {error(e.message); $('r-product-status').textContent = 'Chưa kết nối được dataset. Cần cấu hình database và import dữ liệu.'; $('r-products').setAttribute('aria-busy', 'false');}
  }
  start();
})();
