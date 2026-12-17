"use strict";
const $ = id => document.getElementById(id);
const state = {clips: [], mode: "original", music: null, font: null, selected: null, busy: false, importing: false, info: {}, previewMode: "source", shownResult: null, poll: null};
const fieldIds = ["script", "voice", "voice-volume", "subtitles", "music-volume", "duck", "product", "cta", "extra-text", "transition", "transition-duration", "font-family", "subtitle-size", "output-name", "resolution", "fps", "encoder", "quality", "music-fade-in", "music-fade-out", "look", "video-fade-in", "video-fade-out"];
const modeHelp = {original: "Giữ tiếng Google Flow. Bạn có thể tắt tiếng riêng từng clip.", tts: "Thay tiếng gốc bằng lời thoại của bạn, tạo giọng đọc local.", music: "Tắt toàn bộ tiếng gốc, chỉ sử dụng nhạc nền đã chọn."};
const stages = {preflight: "Kiểm tra clip & cấu hình", voiceover: "Tạo giọng đọc tiếng Việt", assemble: "Ghép clip & chuyển cảnh", subtitles: "Tạo phụ đề", audio_mix: "Trộn giọng đọc & nhạc nền", export: "Xuất MP4", verify: "Kiểm tra video hoàn chỉnh"};
const number = (id, fallback=0) => $(id).value === "" ? fallback : Number($(id).value);
const seconds = value => `${Number(value).toFixed(2)}s`;
const display = value => String(Number(value.toFixed(3)));

function notice(message, success=false) {
  $("alert").textContent = message || "";
  $("alert").classList.toggle("success", success);
  $("alert").hidden = !message;
}
async function api(path, options={}) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Không thể xử lý yêu cầu (${response.status}).`);
  return data;
}
function persist() {
  try {
    const fields = Object.fromEntries(fieldIds.map(id => [id, $(id).type === "checkbox" ? $(id).checked : $(id).value]));
    sessionStorage.setItem("composer-draft", JSON.stringify({session: state.info.session_id, fields, clips: state.clips, mode: state.mode, music: state.music, font: state.font, selected: state.selected}));
  } catch (_) { /* The tool also works with browser storage disabled. */ }
}
function restore() {
  try {
    const draft = JSON.parse(sessionStorage.getItem("composer-draft"));
    if (!draft) return;
    if(draft.session !== state.info.session_id) {
      const ids=new Set(state.info.asset_ids||[]);
      if(!draft.clips.every(clip=>ids.has(clip.id))||(draft.music&&!ids.has(draft.music.id))||(draft.font&&!ids.has(draft.font.id)))return;
    }
    for (const id of fieldIds) if (id in draft.fields) {
      if ($(id).type === "checkbox") $(id).checked = draft.fields[id];
      else $(id).value = draft.fields[id];
    }
    Object.assign(state, {clips: draft.clips.map(({sourceIn,sourceOut,...clip})=>clip), mode: draft.mode, music: draft.music, font: draft.font, selected: draft.selected});
  } catch (_) {}
}
function clipSchedule() {
  const fps = number("fps", 30);
  // Match Python round-to-even at exact half-frame boundaries in the engine.
  const frameRound = n => {const low=Math.floor(n);return n-low===.5 ? low+(low%2) : Math.round(n);};
  const overlap = $("transition").value === "none" ? 0 : frameRound(number("transition-duration", .3)*fps);
  let cursor=0;
  return state.clips.map((clip,i)=>{
    const frames=frameRound(clip.duration*fps);
    const entry={start:cursor/fps,end:(cursor+frames)/fps,duration:frames/fps};
    cursor+=frames-(i<state.clips.length-1?overlap:0);
    return entry;
  });
}
function totalDuration() {
  return Math.max(0,clipSchedule().at(-1)?.end||0);
}
function clipError(clip, i) {
  if (!Number.isFinite(clip.duration)||clip.duration<=0) return "Không đọc được thời lượng video. Hãy import lại clip.";
  if (!Number.isFinite(clip.volume)||clip.volume<0||clip.volume>4) return "Âm lượng cần nằm trong 0–4.";
  const fps = number("fps", 30);
  const duration = clipSchedule()[i].duration;
  if (duration < 1/fps) return "Clip phải có ít nhất một frame.";
  const t = $("transition").value === "none" ? 0 : Math.round(number("transition-duration", .3)*fps)/fps;
  if (!Number.isFinite(t) || t < 0 || t > 2) return "Thời gian chuyển cảnh cần nằm trong 0–2 giây.";
  const overlaps = (i>0 ? t : 0) + (i<state.clips.length-1 ? t : 0);
  if (overlaps >= duration) return "Clip quá ngắn cho chuyển cảnh. Hãy giảm thời gian chuyển cảnh.";
  return "";
}
function refreshSummary() {
  $("preview-layout").disabled=!state.clips.length||state.busy||state.importing;
  const total = totalDuration();
  $("summary").textContent = state.clips.length ? `${state.clips.length} clip · ≈ ${seconds(total)}` : "Chưa có clip";
  let invalid = false;
  document.querySelectorAll(".clip-card").forEach((card,i) => {
    const error = clipError(state.clips[i],i);
    card.querySelector(".clip-error").textContent = error;
    card.querySelector(".clip-error").hidden = !error;
    const timing=clipSchedule()[i];
    card.querySelector(".clip-timing").textContent=`${seconds(timing.start)} → ${seconds(timing.end)} trên video`;
    invalid ||= !!error;
  });
  $("render").disabled = !state.clips.length || invalid || state.busy || state.importing;
  if (!state.busy && !state.shownResult) $("status-label").textContent = state.clips.length ? "Sẵn sàng render" : "Sẵn sàng khi bạn thêm clip";
}
function renderClips() {
  $("clip-list").replaceChildren();
  $("clip-help").hidden = !!state.clips.length;
  state.clips.forEach((clip,i) => {
    const card = $("clip-template").content.firstElementChild.cloneNode(true);
    card.classList.toggle("selected", clip.id === state.selected);
    card.querySelector(".clip-name").textContent = `${String(i+1).padStart(2,"0")}  ${clip.name}`;
    card.querySelector(".clip-meta").textContent = `${clip.width}×${clip.height} · ${clip.codec.toUpperCase()} · ${seconds(clip.duration)}`;
    const img = card.querySelector("img");
    if (clip.thumbnail) img.src = clip.thumbnail; else img.hidden = true;
    card.querySelector(".clip-thumb").addEventListener("click", () => selectClip(clip.id));
    const keep = card.querySelector("[data-field=keepAudio]");
    keep.checked = state.mode === "original" && clip.keepAudio;
    keep.disabled = state.mode !== "original" || !clip.hasAudio;
    if (!clip.hasAudio) keep.parentElement.title = "Clip này không có âm thanh gốc";
    keep.addEventListener("change", () => {clip.keepAudio = keep.checked; gain.disabled = !keep.checked; persist();});
    const gain = card.querySelector("[data-field=volume]");
    gain.value = clip.volume;
    gain.disabled = !keep.checked;
    gain.addEventListener("change", () => {clip.volume = Number(gain.value);refreshSummary();persist();});
    for (const action of ["up","down","remove"]) {
      const button = card.querySelector(`[data-action=${action}]`);
      button.disabled = (action === "up" && i === 0) || (action === "down" && i === state.clips.length-1);
      button.addEventListener("click", () => {
        if (action === "remove") {
          state.clips.splice(i,1);
          if (state.selected === clip.id) {
            state.selected = state.clips[Math.min(i,state.clips.length-1)]?.id || null;
            if (state.selected) selectClip(state.selected); else clearPreview();
          }
        } else {
          const j = i + (action === "up" ? -1 : 1);
          [state.clips[i],state.clips[j]] = [state.clips[j],state.clips[i]];
        }
        renderClips(); persist();
      });
    }
    $("clip-list").append(card);
  });
  refreshSummary();
}
function clearPreview() {
  $("preview").pause(); $("preview").removeAttribute("src"); $("preview").load();
  $("preview").hidden = true; $("preview-empty").hidden = false;$("layout-preview").hidden=true;
  $("preview-caption").textContent = "Chưa chọn clip";
}
function selectClip(id) {
  const clip = state.clips.find(c => c.id === id);
  if (!clip) return;
  state.selected = id; state.previewMode = "source";$("layout-preview").hidden=true;$("layout-hint").hidden=true;
  const video = $("preview");
  video.pause(); video.src = clip.url; video.hidden = false; $("preview-empty").hidden = true;
  video.onloadedmetadata = () => {video.currentTime=0;};
  $("preview-heading").textContent = "Xem trước clip";
  $("preview-badge").textContent = `${state.clips.indexOf(clip)+1} / ${state.clips.length}`;
  $("preview-caption").textContent = `${clip.name} · Toàn bộ clip · ${seconds(clip.duration)}`;
  document.querySelectorAll(".clip-card").forEach((card,i) => card.classList.toggle("selected",state.clips[i].id === id));
  persist();
}
function refreshMode() {
  document.querySelectorAll("[data-mode]").forEach(button => {const active=button.dataset.mode === state.mode; button.classList.toggle("active",active);button.setAttribute("aria-pressed",String(active));});
  $("tts-fields").hidden = state.mode !== "tts";
  $("mode-help").textContent = modeHelp[state.mode];
  if (state.mode === "tts" && !state.info.tts_installed) $("mode-help").textContent += " Cần chạy setup.cmd tts để cài giọng đọc local.";
  $("subtitles").disabled = state.mode === "music";
  if (state.mode === "music") $("subtitles").checked = false;
  $("subtitle-help").textContent = state.mode === "tts" ? "Lấy timing theo câu từ giọng đọc, không cần Whisper." : state.mode === "music" ? "Không có lời nói để tạo phụ đề." : "Nhận dạng lời nói trong clip bằng Whisper local.";
  if (state.mode === "original" && (!state.info.asr_installed || !state.info.whisper_model_ready)) $("subtitle-help").textContent += " Cài bằng setup.cmd all trước khi bật.";
  renderClips();
}
function refreshMusic() {
  $("music-name").textContent = state.music?.name || "Nhạc nền";
  $("music-detail").textContent = state.music ? "Đã import · nghe thử bên dưới" : "Chưa chọn file nhạc";
  $("remove-music").hidden = !state.music;
  $("music-preview").hidden = !state.music;
  if (state.music) $("music-preview").src = state.music.url;
  else {$("music-preview").pause();$("music-preview").removeAttribute("src");}
}
function updateRanges() {
  $("voice-volume-label").textContent = `${Math.round(number("voice-volume",1)*100)}%`;
  $("music-volume-label").textContent = `${Math.round(number("music-volume",.12)*100)}%`;
  $("transition-duration").disabled = $("transition").value === "none";
}
function setBusy(busy) {
  state.busy = busy;
  document.body.classList.toggle("busy",busy);
  document.querySelectorAll(".workspace input,.workspace select,.workspace textarea,.workspace button").forEach(element => {if(element.id !== "cancel") element.disabled=busy;});
  $("cancel").hidden = !busy;
  $("render").textContent = busy ? "Render đang chạy…" : "▶  Render video";
  if (!busy) {refreshMode();updateRanges();ComposerDesign.refresh();}
}
async function upload(file, kind) {
  return api(`/api/assets?kind=${encodeURIComponent(kind)}&name=${encodeURIComponent(file.name)}`, {method:"POST",body:file,headers:{"Content-Type":"application/octet-stream"}});
}
async function importClips(files) {
  if (state.busy || state.importing) return;
  notice(""); state.importing=true;refreshSummary();
  const collator = new Intl.Collator("vi",{numeric:true,sensitivity:"base"});
  const ordered = [...files].sort((a,b) => collator.compare(a.name,b.name));
  if (state.clips.length+ordered.length>50) {state.importing=false;notice("Mỗi video hỗ trợ tối đa 50 clip.");refreshSummary();return;}
  const errors=[];
  for (let i=0;i<ordered.length;i++) {
    const file=ordered[i];
    if (!/\.mp4$/i.test(file.name)) {errors.push(`${file.name}: hãy dùng MP4.`);continue;}
    $("import-status").textContent=`Đang import ${i+1}/${ordered.length}: ${file.name}`;
    try {
      const asset=await upload(file,"video");
      state.clips.push({...asset,keepAudio:asset.hasAudio,volume:1});
      renderClips();
      if (!state.selected) selectClip(asset.id);
    } catch(error) {errors.push(`${file.name}: ${error.message}`);}
  }
  state.importing=false;$("import-status").textContent=errors.length ? "Một số file chưa được import." : `Đã import ${ordered.length} clip.`;
  $("clip-input").value="";refreshSummary();persist();
  if (errors.length) notice(errors.join("\n"));
}
function makeJob(preview=false) {
  if (!state.clips.length) throw new Error("Hãy thêm ít nhất một clip MP4.");
  for (let i=0;i<state.clips.length;i++) {const error=clipError(state.clips[i],i);if(error)throw new Error(`Clip ${i+1}: ${error}`);}
  if (!preview && state.mode === "tts" && !$("script").value.trim()) throw new Error("Hãy nhập lời thoại để tạo giọng đọc.");
  if (!preview && state.mode === "tts" && !state.info.tts_installed) throw new Error("Chưa cài VieNeu. Chạy setup.cmd tts, rồi mở lại giao diện.");
  if (!preview && state.mode === "music" && !state.music) throw new Error("Chế độ chỉ nhạc cần một file nhạc nền.");
  if (!preview && $("subtitles").checked && state.mode === "original" && (!state.info.asr_installed || !state.info.whisper_model_ready)) throw new Error("Phụ đề tiếng gốc cần Whisper local. Chạy setup.cmd all để cài và tải model.");
  if (!preview && $("subtitles").checked && state.mode === "original" && !state.clips.some(c=>c.keepAudio&&c.hasAudio)) throw new Error("Hãy giữ tiếng gốc ít nhất một clip để tạo phụ đề.");
  const [width,height]=$("resolution").value.split("x").map(Number);
  const clips=state.clips.map((c,i)=>{
    const clip={path:`asset:${c.id}`,keepAudio:state.mode==="original"&&c.keepAudio,volume:c.volume};
    if(i<state.clips.length-1&&$("transition").value!=="none")clip.transition={type:$("transition").value,duration:number("transition-duration",.3)};
    return clip;
  });
  const job={version:1,output:$("output-name").value.trim()||"affiliate.mp4",clips,audio:{mode:state.mode,normalizeOriginal:true},script:$("script").value,
    voiceover:{enabled:state.mode==="tts",voice:$("voice").value||"Hải Đăng",volume:number("voice-volume",1)},
    subtitles:{mode:$("subtitles").checked?(state.mode==="tts"?"tts":"auto"):"none",source:state.mode==="tts"?"narration":"original",language:"vi",...ComposerDesign.read("caption")},
    settings:{width,height,fps:number("fps",30),encoder:$("encoder").value,crf:number("quality",20),threads:4,look:$("look").value,fadeIn:number("video-fade-in"),fadeOut:number("video-fade-out")},font:{family:$("font-family").value.trim()||"Arial"}};
  if(state.music)job.music={path:`asset:${state.music.id}`,volume:number("music-volume",.12),duck:$("duck").checked,fadeIn:number("music-fade-in",.4),fadeOut:number("music-fade-out",1)};
  if(state.font)job.font.file=`asset:${state.font.id}`;
  if($("product").value.trim())job.product={text:$("product").value.trim(),...ComposerDesign.read("product")};
  if($("cta").value.trim())job.cta={text:$("cta").value.trim(),...ComposerDesign.read("cta")};
  if($("extra-text").value.trim()) {
    const overlay={text:$("extra-text").value.trim(),...ComposerDesign.read("extra")};
    if(overlay.start!==undefined&&(overlay.start>=totalDuration()||(overlay.end!==undefined&&(overlay.end<=overlay.start||overlay.end>totalDuration()+.01))))throw new Error("Khoảng hiển thị text phải nằm trong video.");
    job.overlays=[overlay];
  }
  return job;
}
async function pollStatus() {
  try {
    const status=await api("/api/status");
    if(status.state==="idle")return;
    $("elapsed").textContent=`${Math.round(status.elapsed_seconds)}s`;
    $("progress").value=status.progress||0;
    if(status.state==="rendering") {
      if(!state.busy)setBusy(true);
      const stage=status.stage.startsWith("normalize_clip_")?`Xử lý clip ${Number(status.stage.split("_").at(-1))}`:stages[status.stage]||"Đang render";
      $("status-label").textContent=stage;
      $("status-detail").textContent=`${status.completed_stages}/${status.total_stages} công đoạn hoàn tất`;
      if(!state.poll)state.poll=setInterval(pollStatus,1000);
    } else {
      clearInterval(state.poll);state.poll=null;
      if(state.busy)setBusy(false);
      if(status.state==="complete") {
        $("status-label").textContent="Video đã sẵn sàng";
        $("status-detail").textContent=`${seconds(status.duration)} · ${status.filename}`;
        $("result-actions").hidden=false;
        $("download").href=status.download_url;$("download").download=status.filename;
        $("download-config").href=status.config_url;
        if(state.shownResult!==status.id) {
          state.shownResult=status.id;state.previewMode="result";
          $("layout-preview").hidden=true;$("layout-hint").hidden=true;$("preview").pause();$("preview").onloadedmetadata=null;$("preview").src=status.video_url;$("preview").hidden=false;$("preview-empty").hidden=true;
          $("preview-heading").textContent="Video hoàn chỉnh";$("preview-badge").textContent="MP4";
          $("preview-caption").textContent=`${status.filename} · ${seconds(status.duration)}`;
          notice("Video đã render xong. Xem trước hoặc tải MP4 bên dưới.",true);
        }
      } else if(status.state==="failed") {
        $("status-label").textContent="Render chưa thành công";$("status-detail").textContent="Chỉnh cấu hình rồi thử lại.";
        notice(status.error||"Không thể render video. Hãy kiểm tra clip và cấu hình.");
      } else if(status.state==="cancelled") {
        $("status-label").textContent="Đã hủy render";$("status-detail").textContent="Bạn có thể chỉnh cấu hình và render lại.";
      }
    }
  } catch(error) {notice(`Mất kết nối với tool local. Kiểm tra cửa sổ đang chạy tool.\n${error.message}`);clearInterval(state.poll);state.poll=null;if(state.busy)setBusy(false);}
}

$("clip-input").addEventListener("change",event=>importClips(event.target.files));
$("dropzone").addEventListener("click",()=>{if(!state.busy)$("clip-input").click();});
$("dropzone").addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();if(!state.busy)$("clip-input").click();}});
for(const name of ["dragenter","dragover"])$("dropzone").addEventListener(name,event=>{event.preventDefault();$("dropzone").classList.add("dragging");});
for(const name of ["dragleave","drop"])$("dropzone").addEventListener(name,event=>{event.preventDefault();$("dropzone").classList.remove("dragging");if(name==="drop")importClips(event.dataTransfer.files);});
document.querySelectorAll("[data-mode]").forEach(button=>button.addEventListener("click",()=>{state.mode=button.dataset.mode;if(state.mode==="tts")$("subtitles").checked=true;refreshMode();persist();}));
$("music-input").addEventListener("change",async event=>{
  const file=event.target.files[0];if(!file)return;
  state.importing=true;refreshSummary();notice("");
  try {state.music=await upload(file,"audio");refreshMusic();persist();} catch(error){notice(error.message);} finally {state.importing=false;refreshSummary();event.target.value="";}
});
$("remove-music").addEventListener("click",()=>{state.music=null;refreshMusic();persist();});
$("font-input").addEventListener("change",async event=>{
  const file=event.target.files[0];if(!file)return;
  state.importing=true;refreshSummary();
  try {state.font=await upload(file,"font");$("font-name").textContent=`${file.name} · Nhập đúng tên family của font ở trên.`;persist();} catch(error){notice(error.message);} finally{state.importing=false;refreshSummary();}
});
for(const id of ComposerDesign.init(()=>{updateRanges();refreshSummary();persist();}))if(!fieldIds.includes(id))fieldIds.push(id);
for(const id of fieldIds)$(id).addEventListener("input",()=>{updateRanges();refreshSummary();ComposerDesign.refresh();persist();});
$("render").addEventListener("click",async()=>{
  try {
    const job=makeJob();notice("");$("result-actions").hidden=true;setBusy(true);$("progress").value=0;$("status-label").textContent="Đang chuẩn bị render";
    await api("/api/render",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(job)});
    await pollStatus();
  } catch(error){setBusy(false);notice(error.message);}
});
$("cancel").addEventListener("click",async()=>{try{await api("/api/cancel",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});await pollStatus();}catch(error){notice(error.message);}});
async function init() {
  try {
    state.info=await api("/api/info");
    $("voice").replaceChildren(...state.info.voices.map(name=>{const option=document.createElement("option");option.textContent=name;option.value=name;return option;}));
    $("voice").value=state.info.voices.includes("Hải Đăng")?"Hải Đăng":state.info.voices[0];
    restore();refreshMode();refreshMusic();updateRanges();ComposerDesign.refresh();
    if(state.font)$("font-name").textContent=state.font.name;
    if(state.selected)selectClip(state.selected);
    await pollStatus();
  } catch(error){notice(error.message);}
}
$("preview-layout").addEventListener("click",async()=>{
  try {
    const project=makeJob(true);
    notice("");$("preview-layout").disabled=true;$("preview-layout").textContent="Đang tạo…";
    const result=await api("/api/preview",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({project,target:$("preview-target").value})});
    $("preview").pause();$("preview").hidden=true;$("preview-empty").hidden=true;
    $("layout-preview").src=result.url;$("layout-preview").hidden=false;$("layout-hint").hidden=false;
    state.previewMode="layout";$("preview-heading").textContent="Khung hình bố cục";$("preview-badge").textContent="FFmpeg";
    $("preview-caption").textContent=`${result.label} · ${seconds(result.time)} trên video`;
  } catch(error){notice(error.message);} finally{$("preview-layout").textContent="Xem bố cục";refreshSummary();}
});
init();
