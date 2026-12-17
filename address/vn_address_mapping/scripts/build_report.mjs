import fs from 'node:fs/promises';
import path from 'node:path';
import {Workbook, SpreadsheetFile} from '@oai/artifact-tool';

const [input, output] = process.argv.slice(2);
const data = JSON.parse(await fs.readFile(input, 'utf8'));
const wb = Workbook.create();
const summary=wb.worksheets.add('Tong_hop');
const links = [];
const sheets = [];
const family = 'Helvetica Neue';
const safe = v => typeof v === 'string' && /^[=+\-@]/.test(v.trimStart()) ? `'${v}` : v;
const column = n => { let s='';for(n++;n>0;n=Math.floor((n-1)/26))s=String.fromCharCode(65+(n-1)%26)+s;return s; };

function table(name, title, headers, rows, widths) {
  const s = wb.worksheets.add(name);
  s.showGridLines = false;
  const last = column(headers.length);
  const end = 6 + rows.length;
  s.getRange(`B2:${last}${Math.max(8,end)}`).format.font = {name:family,size:10,color:'#202020'};
  s.getRange(`B2:${last}${Math.max(8,end)}`).format.verticalAlignment='center';
  s.getRange('A1:A3').format.columnWidth=2.7109375;
  s.getRange('B2').values=[[title]];
  s.getRange('B2').format.font={name:family,size:14,bold:true,color:'#233B50'};
  s.getRange(`B2:${last}2`).format.borders={bottom:{style:'thin',color:'#C8D3DB'}};
  s.getRange('B3').values=[[name]];
  s.getRange('B5').values=[['Dữ liệu tại '+new Date(data.summary.generated_at).toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'})]];
  s.getRange('B5').format.font={name:family,size:10,italic:true,color:'#666666'};
  s.getRange(`B6:${last}6`).values=[headers];
  s.getRange(`B6:${last}6`).format={fill:'#F2F2F2',font:{name:family,size:10,bold:true},horizontalAlignment:'center',verticalAlignment:'center',wrapText:true,rowHeight:30};
  if(rows.length){
    s.getRange(`B7:${last}${end}`).values=rows.map(r=>r.map(safe));
    s.getRange(`B7:${last}${end}`).format.rowHeight=14;
  }
  widths.forEach((w,i)=>{s.getRange(`${column(i+1)}2:${column(i+1)}${end}`).format.columnWidth=w;});
  s.freezePanes.freezeRows(6);s.freezePanes.freezeColumns(3);
  sheets.push({name,end,last});
  return s;
}

const provinces=data.provinces.map(p=>[p.province_code,p.province_name,p.wards,p.old_villages,p.new_villages,p.old_with_evidence,p.old_verified_ready,p.old_without_mapping,null,null]);
const p=table('Theo_tinh','Độ phủ mapping thôn cũ sang mới theo tỉnh',
 ['Mã tỉnh','Tỉnh, thành','Số xã','Thôn cũ','Thôn mới','Có bằng chứng','Đủ điều kiện','Chưa có mapping','% bằng chứng','% đủ điều kiện'],provinces,[9,29,10,12,12,17,17,20,17,18]);
p.getRange(`B7:B${provinces.length+6}`).setNumberFormat('00');
for(let i=0;i<provinces.length;i++){
 const r=i+7;p.getRange(`J${r}`).formulas=[[`=IFERROR(G${r}/E${r},"n.a.")`]];p.getRange(`K${r}`).formulas=[[`=IFERROR(H${r}/E${r},"n.a.")`]];
}
p.getRange(`D7:I${6+provinces.length}`).setNumberFormat('#,##0');
p.getRange(`D7:K${6+provinces.length}`).format.horizontalAlignment='right';
p.getRange(`J7:K${6+provinces.length}`).setNumberFormat('0.0%');

const ws=data.wards.map(w=>[w.province_code,w.province_name,w.ward_code,w.ward_name,w.old_villages,w.new_villages,w.old_with_evidence,w.old_verified_ready,w.old_without_mapping,null,w.source_documents,w.documents_pending,w.status]);
const w=table('Theo_xa','Độ phủ và tình trạng nguồn theo xã',
 ['Mã tỉnh','Tỉnh, thành','Mã xã','Xã, phường','Thôn cũ','Thôn mới','Có bằng chứng','Đủ điều kiện','Chưa có mapping','% bằng chứng','Nguồn','Đang chờ tải','Trạng thái'],ws,[9,27,10,30,11,11,17,17,19,17,10,15,34]);
w.getRange(`B7:B${ws.length+6}`).setNumberFormat('00');w.getRange(`D7:D${ws.length+6}`).setNumberFormat('00000');
for(let i=0;i<ws.length;i++){const r=i+7;w.getRange(`K${r}`).formulas=[[`=IFERROR(H${r}/F${r},"n.a.")`]];}
w.getRange(`F7:N${ws.length+6}`).format.horizontalAlignment='right';
w.getRange(`F7:J${ws.length+6}`).setNumberFormat('#,##0');
w.getRange(`K7:K${ws.length+6}`).setNumberFormat('0.0%');

const dr=data.documents.map(d=>[d.id,d.province_codes,d.ward_codes,d.state,d.mime,d.http_status,d.page_count,`Nguồn ${d.id}`,String(d.error||d.parse_warnings||'').slice(0,220)]);
const ds=table('Tai_lieu','Tài liệu nguồn và trạng thái xử lý',
 ['ID','Mã tỉnh','Mã xã','Trạng thái','Định dạng','HTTP','Trang','Liên kết nguồn','Lỗi hoặc cảnh báo'],dr,[9,12,22,27,13,10,10,20,65]);
ds.getRange(`C7:C${dr.length+6}`).setNumberFormat('00');ds.getRange(`D7:D${dr.length+6}`).setNumberFormat('00000');
ds.getRange(`H7:H${dr.length+6}`).format.horizontalAlignment='center';
ds.getRange(`J7:J${dr.length+6}`).format.wrapText=true;
for(let i=0;i<dr.length;i++)if(String(dr[i][8]).length>65)ds.getRange(`B${i+7}:J${i+7}`).format.rowHeight=42;
data.documents.forEach((d,i)=>{links.push({sheet:'Tai_lieu',cell:`I${i+7}`,url:d.final_url||d.url});});

const ir=data.issues.map(i=>[i.province_code,i.ward_code,i.stage,i.reason,String(i.detail).slice(0,250),i.record_id]);
const es=table('Loi_du_lieu','Các vấn đề đầu vào và tên cần đối chiếu',
 ['Mã tỉnh','Mã xã','Bước','Vấn đề','Chi tiết','Vị trí nguồn'],ir,[10,11,13,49,75,45]);
es.getRange(`B7:B${ir.length+6}`).setNumberFormat('00');es.getRange(`C7:C${ir.length+6}`).setNumberFormat('00000');
es.getRange(`F7:G${ir.length+6}`).format.wrapText=true;
for(let i=0;i<ir.length;i++)if(String(ir[i][4]).length>75||String(ir[i][5]).length>45)es.getRange(`B${i+7}:G${i+7}`).format.rowHeight=42;

const mr=data.poc_mappings.map(m=>[m.ward_name,m.old_village_name,m.new_village_name,m.mapping_type,m.document_status,m.source_page,m.verification_status,m.requires_review,m.source_url]);
table('PoC','Mapping của bốn xã kiểm chứng ban đầu',
 ['Xã','Thôn cũ','Thôn mới','Quan hệ','Loại văn bản','Trang, bảng','Tình trạng xác minh','Cần duyệt','Nguồn'],mr,[25,29,29,15,24,33,42,13,20]);
data.poc_mappings.forEach((m,i)=>{links.push({sheet:'PoC',cell:`J${i+7}`,url:m.source_url});});
if(mr.length) wb.worksheets.getItem('PoC').getRange(`J7:J${mr.length+6}`).values=mr.map((_,i)=>[`Nguồn ${i+1}`]);

summary.showGridLines=false;
summary.getRange('B2:H24').format={font:{name:family,size:10,color:'#202020'},verticalAlignment:'center',rowHeight:14};
summary.getRange('A1:A24').format.columnWidth=2.7109375;
summary.getRange('B2:H2').format.borders={bottom:{style:'thin',color:'#C8D3DB'}};
summary.getRange('B2').values=[['Mapping thôn, ấp và tổ dân phố 2026']];
summary.getRange('B2').format.font={name:family,size:14,bold:true,color:'#233B50'};
summary.getRange('B3').values=[['Tong_hop']];
summary.getRange('B5:C13').values=[
 ['Chỉ tiêu','Số lượng'],['Tỉnh, thành',data.summary.provinces],['Xã, phường',data.summary.wards],
 ['Thôn cũ',null],['Thôn mới',null],['Thôn cũ có bằng chứng',null],['Thôn cũ đủ điều kiện',null],
 ['Bản ghi mapping',data.summary.mapping_records],['Chờ xử lý hoặc duyệt',data.summary.unresolved_or_review_required]];
summary.getRange('B5:C5').format={fill:'#F2F2F2',font:{name:family,size:10,bold:true},horizontalAlignment:'center'};
for(const [r,col] of [[8,'E'],[9,'F'],[10,'G'],[11,'H']])summary.getRange(`C${r}`).formulas=[[`=SUM(Theo_tinh!${col}7:${col}${provinces.length+6})`]];
summary.getRange('C6:C13').setNumberFormat('#,##0');summary.getRange('C6:C13').format.horizontalAlignment='right';
summary.getRange('B16').values=[['Cách đọc kết quả']];summary.getRange('B16').format.font={name:family,size:10,bold:true,color:'#233B50'};
summary.getRange('B18').values=[['Có bằng chứng: quan hệ khớp danh mục và nội dung nguồn; có thể vẫn là phương án.']];
summary.getRange('B20').values=[['Đủ điều kiện: văn bản chính thức, ngày hiệu lực và phạm vi rõ, không phát hiện xung đột.']];
summary.getRange('B22').values=[['Hai file Excel đầu vào được giữ nguyên. Nguồn bị chặn và thôn chưa rõ nằm trong CSV chi tiết.']];
summary.getRange('B24').values=[['Thời điểm: '+new Date(data.summary.generated_at).toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'})]];
summary.getRange('B2:B24').format.columnWidth=37;summary.getRange('C2:C24').format.columnWidth=16;
summary.getRange('D2:H24').format.columnWidth=14;
// Create the main view first in tab order via the public position API if supported
// by export; otherwise Theo_tinh remains a complete first view.
// Keep long explanations on a single line across otherwise empty cells.
wb.recalculate();
await fs.mkdir(path.dirname(output),{recursive:true});
await (await SpreadsheetFile.exportXlsx(wb)).save(output);
await fs.writeFile(path.join(path.dirname(input),'report_links.json'),JSON.stringify(links));
for(const s of [...sheets,{name:'Tong_hop',last:'H',end:24}]){
 const range=s.name==='Tong_hop'?'B2:H24':`B2:${s.last}${Math.min(s.end,13)}`;
 try{
  const png=await wb.render({sheetName:s.name,range,scale:1.4,format:'png'});
  await fs.writeFile(path.join(path.dirname(input),'previews',`report-${s.name}.png`),new Uint8Array(await png.arrayBuffer()));
 }catch(e){console.error('Preview unavailable:',s.name,e.message);}
}
console.log('Report exported:',output);
