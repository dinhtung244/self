"use strict";
window.ComposerDesign = (() => {
  const node = id => document.getElementById(id);
  const prefixes = ["product", "cta", "extra", "caption"];
  const keys = ["fontSize","color","position","align","appearance","backgroundColor","animation","margin","fontFamily","bold","backgroundOpacity","outlineColor","outlineWidth","shadow","letterSpacing"];
  const timingKeys = ["display","duration","start","end"];
  const id = (prefix,key) => prefix === "caption" && key === "fontSize" ? "subtitle-size" : `${prefix}-${key}`;
  const common = {fontSize:60,color:"#FFFFFF",position:"top",align:"center",appearance:"plain",backgroundColor:"#111827",backgroundOpacity:.8,outlineColor:"#101010",outlineWidth:2,shadow:1,animation:"fade",margin:10,fontFamily:"",bold:true,letterSpacing:0,display:"all",duration:4,start:0,end:""};
  const presets = {
    clean: {
      product:{position:"top",align:"left",margin:8,appearance:"box",backgroundColor:"#152238",fontSize:60,animation:"slide",display:"intro",duration:4},
      cta:{position:"bottom",fontSize:64,appearance:"band",backgroundColor:"#3262EE",backgroundOpacity:.96,outlineWidth:0,shadow:0,animation:"pop",display:"outro",duration:4},
      caption:{position:"bottom",margin:23,fontSize:52,appearance:"plain",outlineWidth:3,animation:"none"},
      look:"original",transition:.3,fadeIn:.15,fadeOut:.25,musicIn:.4,musicOut:1
    },
    premium: {
      product:{fontFamily:"Georgia",color:"#F1DCAB",fontSize:64,bold:false,letterSpacing:2,appearance:"plain",outlineWidth:1,shadow:2,position:"top",margin:12,animation:"fade",display:"intro",duration:5},
      cta:{color:"#F1DCAB",fontSize:58,appearance:"box",backgroundColor:"#0E1728",backgroundOpacity:.9,shadow:0,letterSpacing:.8,position:"bottom",margin:11,animation:"fade",display:"outro",duration:4},
      caption:{color:"#FFF6DF",fontSize:48,appearance:"box",backgroundColor:"#0E1728",backgroundOpacity:.65,outlineWidth:0,shadow:0,position:"bottom",margin:24,animation:"none"},
      look:"cinema",transition:.5,fadeIn:.35,fadeOut:.5,musicIn:.8,musicOut:1.4
    },
    offer: {
      product:{fontSize:64,appearance:"band",backgroundColor:"#E95A49",backgroundOpacity:.96,outlineWidth:0,position:"top",animation:"slide",display:"intro",duration:3},
      cta:{color:"#182235",fontSize:72,appearance:"band",backgroundColor:"#FFD447",backgroundOpacity:1,outlineWidth:0,shadow:0,position:"bottom",margin:12,animation:"pop",display:"outro",duration:5},
      caption:{fontSize:56,position:"bottom",margin:25,outlineWidth:4,animation:"none"},
      look:"crisp",transition:.2,fadeIn:.1,fadeOut:.2,musicIn:.2,musicOut:.6
    }
  };
  let callback = () => {};
  let activePreset = null;
  const options = values => values.map(([value,label])=>`<option value="${value}">${label}</option>`).join("");
  function editor(prefix) {
    const field = (key,label,content) => `<label class="field">${label}${content.replaceAll("$ID",id(prefix,key))}</label>`;
    const select = (key,label,values) => field(key,label,`<select id="$ID">${options(values)}</select>`);
    const numeric = (key,label,min,max,step=1) => field(key,label,`<input id="$ID" type="number" min="${min}" max="${max}" step="${step}">`);
    const color = (key,label) => field(key,label,'<input id="$ID" type="color">');
    const timing = prefix === "caption" ? "" : `<div class="two-fields">${select("display","Khi nào xuất hiện",[["intro","Đầu video"],["all","Suốt video"],["outro","Cuối video"],["custom","Khoảng thời gian riêng"]])}${numeric("duration","Hiển thị trong (giây)",.1,120,.1)}</div><div class="two-fields custom-timing" id="${prefix}-custom-timing">${numeric("start","Từ giây",0,86400,.1)}${numeric("end","Đến giây · trống = hết video",0,86400,.1)}</div>`;
    node(`${prefix}-style`).innerHTML = `
      <div class="style-sample-frame"><div class="style-sample" id="${prefix}-sample"></div></div>
      <div class="two-fields">${numeric("fontSize","Cỡ chữ",12,160)}${color("color","Màu chữ")}</div>
      <div class="two-fields">${select("position","Vị trí",[["top","Phía trên"],["center","Chính giữa"],["bottom","Phía dưới"]])}${select("align","Căn chữ",[["left","Trái"],["center","Giữa"],["right","Phải"]])}</div>
      <div class="two-fields">${select("appearance","Kiểu trình bày",[["plain","Chữ có viền"],["box","Nhãn có nền"],["band","Thanh nền ngang"]])}${color("backgroundColor","Màu nền")}</div>
      <div class="two-fields">${select("animation","Xuất hiện",[["none","Đứng yên"],["fade","Mờ dần"],["slide","Trượt nhẹ lên"],["pop","Bật nổi"]])}${numeric("margin","Cách mép khung (%)",0,30,.5)}</div>
      ${timing}
      <details class="style-advanced"><summary>Font, viền &amp; độ đậm nền</summary>
        ${select("fontFamily","Font chữ",[["","Theo font chung"],["Arial","Arial · gọn, dễ đọc"],["Georgia","Georgia · thanh lịch"],["Verdana","Verdana"],["Tahoma","Tahoma"],["Trebuchet MS","Trebuchet MS"]])}
        <label class="check-row"><input id="${id(prefix,"bold")}" type="checkbox"> In đậm</label>
        <div class="two-fields">${color("outlineColor","Màu viền chữ")}${numeric("outlineWidth","Độ dày viền",0,10,.5)}</div>
        <div class="two-fields">${numeric("backgroundOpacity","Độ đậm nền (0–1)",0,1,.05)}${numeric("shadow","Bóng chữ",0,10,.5)}</div>
        ${numeric("letterSpacing","Giãn chữ",0,12,.2)}
        <p class="helper">Cỡ chữ theo khung rộng 1080px, tự scale khi xuất. Nhãn có nền dùng khoảng đệm thay cho viền.</p>
      </details>`;
    for (const key of [...keys,...(prefix==="caption"?[]:timingKeys)]) {
      node(id(prefix,key)).addEventListener("input",()=>{
        activePreset=null;highlight();refresh();focus(prefix);callback();
      });
    }
  }
  function write(prefix,values) {
    for (const [key,value] of Object.entries({...common,...values})) {
      const element=node(id(prefix,key));if(!element)continue;
      if(element.type==="checkbox")element.checked=value;else element.value=value;
    }
  }
  function read(prefix) {
    const result={};
    for(const key of keys) {
      const element=node(id(prefix,key));
      result[key]=element.type==="checkbox"?element.checked:element.type==="number"?Number(element.value):element.value;
    }
    if(!result.fontFamily)delete result.fontFamily;
    if(prefix!=="caption") {
      const display=node(id(prefix,"display")).value;
      if(display==="custom") {
        result.start=Number(node(id(prefix,"start")).value);
        if(node(id(prefix,"end")).value!=="")result.end=Number(node(id(prefix,"end")).value);
      } else {result.display=display;result.duration=Number(node(id(prefix,"duration")).value);}
    }
    return result;
  }
  function highlight() {
    document.querySelectorAll("[data-preset]").forEach(button=>{
      button.classList.toggle("active",button.dataset.preset===activePreset);
      button.setAttribute("aria-pressed",String(button.dataset.preset===activePreset));
    });
  }
  function focus(prefix) {
    if(prefix==="caption"){node("preview-target").value="caption";return;}
    document.querySelectorAll("[data-design]").forEach(button=>{
      const active=button.dataset.design===prefix;
      button.setAttribute("aria-selected",String(active));node(`design-${button.dataset.design}`).hidden=!active;
    });
    node("preview-target").value=prefix;
  }
  function refresh() {
    for(const prefix of prefixes) {
      const style=read(prefix);
      const sample=node(`${prefix}-sample`);
      const content=prefix==="caption" ? (node("script").value.trim().split(/[.!?\n]/)[0]||"Phụ đề tiếng Việt rõ ràng, dễ đọc") : node(prefix==="extra"?"extra-text":prefix).value.trim()||({product:"TÊN SẢN PHẨM",cta:"XEM ƯU ĐÃI NGAY",extra:"Một thông điệp nổi bật"}[prefix]);
      sample.textContent=content;
      sample.style.fontSize=`${Math.min(30,Math.max(13,style.fontSize*.28))}px`;
      sample.style.fontFamily=style.fontFamily||node("font-family").value||"Arial";
      sample.style.fontWeight=style.bold?"700":"400";
      sample.style.color=style.color;
      sample.style.letterSpacing=`${style.letterSpacing*.28}px`;
      sample.style.textAlign=style.align;
      sample.style.backgroundColor=style.appearance==="plain"?"transparent":style.backgroundColor+Math.round(style.backgroundOpacity*255).toString(16).padStart(2,"0");
      sample.style.padding=style.appearance==="plain"?"4px":"9px 13px";
      sample.style.width=style.appearance==="band"?"100%":"fit-content";
      sample.style.textShadow=style.appearance==="box"?"none":`${style.outlineWidth*.3}px 0 ${style.outlineColor},-${style.outlineWidth*.3}px 0 ${style.outlineColor},0 ${style.outlineWidth*.3}px ${style.outlineColor},0 -${style.outlineWidth*.3}px ${style.outlineColor}`;
      sample.dataset.animation=style.animation;
      sample.parentElement.style.justifyContent={left:"flex-start",center:"center",right:"flex-end"}[style.align];
      node(id(prefix,"backgroundColor")).disabled=style.appearance==="plain";
      for(const key of ["outlineColor","outlineWidth"])node(id(prefix,key)).disabled=style.appearance==="box";
      node(id(prefix,"backgroundOpacity")).disabled=style.appearance==="plain";
      if(prefix!=="caption") {
        const display=node(id(prefix,"display")).value;
        node(`${prefix}-custom-timing`).hidden=display!=="custom";
        node(id(prefix,"duration")).disabled=display==="all"||display==="custom";
      }
    }
  }
  function applyPreset(name) {
    const preset=presets[name];
    for(const prefix of ["product","cta","caption"])write(prefix,preset[prefix]);
    write("extra",{position:"center",fontSize:56,appearance:"plain",display:"all"});
    for(const [field,value] of Object.entries({look:preset.look,transition:"fade","transition-duration":preset.transition,"video-fade-in":preset.fadeIn,"video-fade-out":preset.fadeOut,"music-fade-in":preset.musicIn,"music-fade-out":preset.musicOut}))node(field).value=value;
    activePreset=name;highlight();refresh();callback();
  }
  function init(onChange) {
    callback=onChange;
    prefixes.forEach(editor);
    for(const prefix of ["product","cta","caption"])write(prefix,presets.clean[prefix]);
    write("extra",{position:"center",fontSize:56});
    document.querySelectorAll("[data-design]").forEach(button=>button.addEventListener("click",()=>focus(button.dataset.design)));
    document.querySelectorAll("[data-preset]").forEach(button=>button.addEventListener("click",()=>applyPreset(button.dataset.preset)));
    refresh();
    return prefixes.flatMap(prefix=>[...keys,...(prefix==="caption"?[]:timingKeys)].map(key=>id(prefix,key)));
  }
  return {init,read,refresh,focus};
})();
