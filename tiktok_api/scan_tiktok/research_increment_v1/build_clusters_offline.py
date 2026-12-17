import json,re,unicodedata,collections,statistics, pathlib,csv,zipfile
import argparse
ap=argparse.ArgumentParser();ap.add_argument('--products',type=pathlib.Path,required=True);ap.add_argument('--clusters',type=pathlib.Path,required=True);ap.add_argument('--plan',type=pathlib.Path,required=True);ap.add_argument('--results',type=pathlib.Path,required=True);ap.add_argument('--output',type=pathlib.Path,required=True);args=ap.parse_args()
P=json.load(open(args.products));C=json.load(open(args.clusters));F=json.load(open(args.plan));R=json.load(open(args.results))
def norm(s):
 s=unicodedata.normalize('NFKD',str(s).casefold()).replace('đ','d');return ' '.join(re.findall(r'[a-z0-9]+',''.join(x for x in s if not unicodedata.combining(x))))
# Canonical labels plus manually curated synonym phrases. Existing names and query mapping stay stable.
# group | canonical | aliases (semicolon-separated)
raw='''nha_bep|bình nước thể thao|bình thể thao;bình nước tập gym;chai nước thể thao
nha_bep|bình giữ nhiệt inox|bình giữ nhiệt;bình nước giữ nhiệt
nha_bep|ly giữ nhiệt inox|ly giữ nhiệt;cốc giữ nhiệt;cốc cách nhiệt
nha_bep|bình nước nhựa|bình nhựa;bình đựng nước nhựa;chai nước nhựa
nha_bep|ly thủy tinh có ống hút|cốc thủy tinh có ống hút;ly thủy tinh kèm ống hút
nha_bep|cốc thủy tinh|ly thủy tinh;cốc thuỷ tinh
nha_bep|cốc sứ|ly sứ;cốc gốm;ly gốm
nha_bep|ly nhựa|cốc nhựa
nha_bep|bộ bình ly thủy tinh|bộ bình cốc thủy tinh;set bình ly;set bình cốc;bộ bình ly;bộ bình cốc
nha_bep|hộp đựng thực phẩm|hộp bảo quản thực phẩm;hộp đựng đồ ăn;hộp bảo quản đồ ăn;hộp trữ đông;hộp đựng thức ăn
nha_bep|hộp thủy tinh đựng thực phẩm|hộp thủy tinh đựng đồ ăn;hộp thủy tinh chịu nhiệt;hộp cơm thủy tinh
nha_bep|hộp cơm|hộp đựng cơm;cặp lồng cơm;cà men cơm;lunch box;hộp cơm giữ nhiệt
nha_bep|hộp cơm điện|hộp hâm nóng cơm;hộp cơm hâm nóng;cặp lồng điện
nha_bep|túi giữ nhiệt đựng cơm|túi giữ nhiệt hộp cơm;túi giữ nhiệt đựng hộp cơm;túi cơm giữ nhiệt
nha_bep|rổ rửa rau hai lớp|rổ hai lớp;rổ 2 lớp;rổ rá 2 lớp;rổ xoay rửa rau
nha_bep|rổ rá nhà bếp|rổ nhựa;rổ inox;rá inox;rổ đựng rau;rổ rửa rau;rổ thoát nước;rổ vo gạo
nha_bep|dụng cụ bào nạo rau củ|dụng cụ bào rau củ;dao bào rau củ;dao bào;dụng cụ nạo rau củ;dụng cụ thái rau củ;bào sợi;máy bào rau củ;dụng cụ cắt rau củ
nha_bep|dụng cụ mở hộp|đồ khui hộp;dụng cụ khui hộp;đồ mở hộp;dụng cụ mở lon;đồ khui lon;dao mở hộp
nha_bep|dụng cụ mở nắp chai|đồ khui bia;dụng cụ khui bia;dụng cụ mở chai;đồ mở nắp chai;dụng cụ khui chai;khui bia
nha_bep|dụng cụ mở rượu vang|đồ khui rượu;dụng cụ khui rượu;dụng cụ mở nút chai
nha_bep|dụng cụ mở nắp lọ|dụng cụ mở nắp hũ;đồ mở nắp lọ;dụng cụ mở nắp hộp
nha_bep|khuôn làm bánh|khuôn bánh;khuôn nướng bánh;khuôn bánh bông lan;khuôn bánh gato
nha_bep|khuôn silicon làm bánh|khuôn silicon;khuôn silicone;khuôn bánh silicon
nha_bep|khuôn nhôm nướng bánh|khuôn bánh nhôm;khuôn nhôm
nha_bep|khuôn bánh trung thu|khuôn trung thu;khuôn bánh dẻo;khuôn bánh nướng
nha_bep|khuôn bánh flan|khuôn flan;khuôn caramen
nha_bep|khuôn bánh bao|khuôn làm bánh bao
nha_bep|khuôn bánh donut|khuôn donut;khuôn bánh vòng
nha_bep|khuôn bánh tart|khuôn tart
nha_bep|cân tiểu ly điện tử|cân tiểu ly;cân điện tử mini;cân nhà bếp;cân bếp;cân thực phẩm;cân làm bánh
nha_bep|thớt gỗ|thớt tre;thớt gỗ nghiến;thớt gỗ teak
nha_bep|thớt nhựa|thớt pp;thớt nhựa kháng khuẩn
nha_bep|thớt inox|thớt thép không gỉ;thớt inox 304;thớt titanium
nha_bep|thớt nhà bếp|thớt bếp;thớt thái;thớt cắt;thớt kháng khuẩn;thớt 2 mặt;thớt hai mặt
nha_bep|dụng cụ mài dao|đá mài dao;máy mài dao;dụng cụ sắc dao;dụng cụ liếc dao;thanh mài dao;đồ mài dao;mài dao kéo;đá mài
nha_bep|nồi hấp|xửng hấp;xừng hấp;vỉ hấp;chõ hấp;nồi đồ xôi;nồi hấp inox
nha_bep|nồi hấp điện|máy hấp thực phẩm;máy hấp thức ăn;nồi hấp đa năng điện
nha_bep|nồi áp suất|nồi hầm áp suất;nồi áp xuất
nha_bep|nồi áp suất điện|nồi áp suất đa năng điện
nha_bep|nồi đất|nồi sành;nồi gốm;nồi sứ;nồi niêu;niêu đất
nha_bep|nồi cơm điện|nồi cơm mini;nồi nấu cơm
nha_bep|nồi ủ chân không|nồi ủ nhiệt;nồi ủ thức ăn
nha_bep|nồi quánh|quánh inox;quánh nấu bột;nồi nấu bột
nha_bep|nồi inox|nồi thép không gỉ;nồi inox 304
nha_bep|nồi lẩu inox|nồi lẩu;nồi nhúng lẩu
nha_bep|chảo chống dính|chảo không dính;chảo đá chống dính
nha_bep|chảo chiên trứng nhiều ngăn|chảo chiên trứng;chảo 4 ngăn;chảo trứng
nha_bep|khuôn làm đá|khay làm đá;khay đá;khuôn đá;khay đựng đá;khuôn đá viên
nha_bep|phin cà phê|phin cafe;phin pha cà phê;phin pha cafe;phin lọc cà phê;phin lọc cafe
nha_bep|giấy lọc cà phê|giấy lọc cafe;túi lọc cà phê
nha_bep|máy xay cà phê|cối xay cà phê;máy xay cafe;cối xay cafe
nha_bep|ấm pha cà phê moka|bình moka;ấm moka
nha_bep|bình pha cà phê french press|bình french press;bình pha cafe french press
nha_bep|bộ dụng cụ trà đạo|bộ ấm chén trà;bộ trà đạo;ấm chén trà
nha_bep|ấm trà|ấm pha trà;bình pha trà;ấm tử sa
nha_bep|cốc đong định lượng|cốc đong;ly đong;ca đong
nha_bep|muỗng đong|thìa đong;muỗng định lượng;thìa định lượng
nha_bep|kéo nhà bếp|kéo cắt gà;kéo cắt thực phẩm;kéo bếp
nha_bep|bàn nạo rau củ|bàn bào rau củ
nha_bep|hộp đựng gia vị|hộp gia vị;lọ đựng gia vị;lọ gia vị;hũ gia vị
nha_bep|hộp đựng trứng|khay đựng trứng;khay trứng;hộp trứng
nha_bep|hộp đựng gạo|thùng đựng gạo;thùng gạo
nha_bep|bình xịt dầu ăn|chai xịt dầu;bình xịt dầu;lọ xịt dầu
nha_bep|khay úp cốc|giá úp cốc;kệ úp cốc
nha_bep|bộ bát đĩa sứ|bộ chén dĩa sứ;bộ chén đĩa sứ;chén sứ;bát sứ;đĩa sứ;dĩa sứ
nha_bep|bát đĩa inox|bát inox;chén inox;đĩa inox;dĩa inox
nha_bep|bát đĩa nhựa|bát nhựa;chén nhựa;đĩa nhựa;dĩa nhựa
nha_bep|thìa inox|muỗng inox;thìa ăn cơm;muỗng ăn cơm
nha_bep|đũa inox|đũa thép không gỉ
nha_bep|đũa gỗ|đũa gỗ mun;đũa gỗ dừa
nha_bep|vỉ nướng|vỉ nướng thịt;khay nướng;vỉ nướng inox
nha_bep|kẹp gắp thức ăn|kẹp gắp;kẹp gắp đồ ăn;kẹp gắp thịt
nha_cua|khăn lau đa năng|khăn lau microfiber;khăn lau sợi nhỏ;khăn lau xe;khăn lau bếp;giẻ lau đa năng;khăn lau kính
nha_cua|dây lò xo thông cống|dây thông cống;lò xo thông cống;dây thông tắc cống;dây lò xo thông tắc
nha_cua|dụng cụ thông cống|dụng cụ thông tắc;cây thông cống;que thông cống;dụng cụ thông bồn cầu;súng thông cống;pittong thông bồn cầu;pit tông thông bồn cầu
nha_cua|bột thông cống|bột thông tắc;cốm thông cống
nha_cua|thảm nhà tắm|thảm phòng tắm;thảm chống trượt nhà tắm;thảm chống trơn nhà tắm;thảm đá thấm nước;thảm silicon nhà tắm
nha_cua|thảm lau chân|thảm chùi chân;thảm thấm nước;thảm cửa;thảm chân
nha_cua|rèm nhà tắm|rèm phòng tắm;rèm tắm;rèm chắn nước nhà tắm;màn tắm
nha_cua|hộp đựng xà phòng|hộp xà phòng;khay xà phòng;khay đựng xà phòng;giá để xà phòng;kệ xà phòng;hộp đựng bánh xà phòng
nha_cua|bình đựng xà phòng|bình đựng nước rửa tay;chai đựng xà phòng;lọ đựng xà phòng;bình nhấn xà phòng;máy nhả xà phòng;bình tạo bọt rửa tay
nha_cua|hộp đựng quần áo khung thép|hộp vải khung thép;túi khung thép;hộp khung sắt
nha_cua|hộp đựng quần áo|hộp quần áo;thùng đựng quần áo;hộp đựng chăn màn;hộp vải đựng quần áo;hộp lưu trữ quần áo
nha_cua|túi đựng quần áo|túi đựng chăn;túi đựng chăn màn;túi lưu trữ quần áo;túi đựng chăn mền;túi vải đựng quần áo
nha_cua|túi hút chân không quần áo|túi hút chân không đựng quần áo;túi hút chân không chăn màn;túi nén quần áo;túi hút chân không
nha_cua|kệ giày dép|kệ để giày;kệ giày;giá để giày;giá giày;giá dép;kệ dép;kệ đựng giày
nha_cua|tủ giày|tủ đựng giày;tủ để giày;tủ giày dép
nha_cua|hộp đựng giày|hộp giày;hộp nhựa đựng giày
nha_cua|hộp đựng dây điện|hộp giấu dây điện;hộp giấu ổ cắm;hộp đựng ổ cắm;hộp quản lý dây cáp;hộp che ổ điện;hộp giấu dây cáp
nha_cua|kẹp giữ dây điện|kẹp dây điện;kẹp dây cáp;kẹp cố định dây điện;dụng cụ cố định dây điện;kẹp giữ dây cáp
nha_cua|ống bọc dây điện|ống cuốn dây điện;ống luồn dây điện;ống xoắn dây điện
nha_cua|móc treo quần áo|móc áo;móc phơi quần áo;móc phơi đồ;mắc áo;móc quần áo
nha_cua|giá phơi quần áo|giàn phơi quần áo;giàn phơi đồ;sào phơi quần áo;sào phơi đồ;cây phơi quần áo;giá phơi đồ;giàn phơi
nha_cua|giá treo quần áo|kệ treo quần áo;sào treo quần áo;giá treo đồ;kệ treo đồ;cây treo quần áo
nha_cua|dây phơi quần áo|dây phơi đồ;dây phơi thông minh
nha_cua|túi giặt|túi lưới giặt;túi giặt đồ;túi giặt máy;túi giặt quần áo;túi giặt giày
nha_cua|bóng giặt chống rối|bóng giặt;quả bóng giặt
nha_cua|đồng hồ treo tường|đồng hồ gắn tường;đồng hồ treo
nha_cua|đồng hồ để bàn|đồng hồ báo thức;đồng hồ bàn
nha_cua|lọ hoa|bình hoa;lọ cắm hoa;bình cắm hoa;lọ hoa gốm;lọ hoa thủy tinh
nha_cua|khung ảnh|khung hình;khung tranh;khung đựng ảnh;khung để ảnh
nha_cua|hộp quà|hộp đựng quà;hộp quà tặng;hộp quà tết
nha_cua|giấy gói quà|giấy gói hoa;giấy bọc quà;giấy gói bó hoa
nha_cua|giỏ quà tết|giỏ đựng quà;giỏ quà;giỏ gói quà;giỏ mây đựng quà
nha_cua|túi giấy đựng quà|túi giấy quà tặng;túi giấy gói quà;túi đựng quà tặng
nha_cua|nơ gói quà|nơ kéo;nơ ruy băng;nơ trang trí quà
nha_cua|ruy băng trang trí|dây ruy băng;ruy băng gói quà;ruy băng
nha_cua|tem dán quà tết|tem decal thư pháp;tem dán quà;tem trang trí tết
nha_cua|hộp nhựa chia ngăn|hộp chia ngăn;hộp nhựa nhiều ngăn;hộp đựng đồ chia ngăn
nha_cua|hộp đựng giấy vệ sinh|hộp giấy vệ sinh;hộp khăn giấy;hộp đựng khăn giấy
nha_cua|giỏ đựng quần áo gấp gọn|giỏ đựng quần áo;giỏ quần áo;sọt quần áo;giỏ đồ giặt
nha_cua|thùng rác|sọt rác;thùng đựng rác
nha_cua|chổi quét nhà|chổi quét sàn;bộ chổi hót rác;chổi hót rác
nha_cua|cây lau nhà tự vắt|cây lau nhà;chổi lau nhà;dụng cụ lau nhà
nha_cua|chổi cọ vệ sinh|bàn chải vệ sinh;cọ vệ sinh;chổi cọ nhà tắm
nha_cua|cọ bồn cầu silicon|cọ bồn cầu;chổi cọ bồn cầu;bàn chải bồn cầu
nha_cua|kệ nhà tắm dán tường|kệ nhà tắm;kệ phòng tắm;kệ treo nhà tắm
nha_cua|móc treo đồ dán tường|móc dán tường;móc treo tường;móc dính tường
nha_cua|thảm trải sàn|thảm sàn;thảm phòng khách;thảm trải nhà
nha_cua|gương soi|gương trang điểm;gương treo tường;gương để bàn
nha_cua|chổi lăn bụi|cây lăn bụi;con lăn bụi;cây lăn lông
nha_cua|nước tẩy rửa đa năng|dung dịch tẩy rửa đa năng;chất tẩy rửa đa năng
nha_cua|hoa giả|hoa lụa;hoa nhựa;hoa nhân tạo
nha_cua|đèn trang trí|đèn led trang trí;đèn dây trang trí
nha_cua|hộp đựng mỹ phẩm|hộp mỹ phẩm;hộp đựng đồ trang điểm
nha_cua|hộp đựng túi nilon|hộp đựng túi nilong;hộp rút túi nilon;hộp đựng bao rác;hộp đựng túi rác
nha_cua|giỏ đựng đồ|giỏ nhựa đựng đồ;giỏ lưu trữ;sọt đựng đồ
nha_cua|kệ đựng đồ|kệ lưu trữ;kệ sắp xếp đồ
nha_cua|hộp đựng đồ|hộp lưu trữ;thùng đựng đồ;hộp nhựa đựng đồ
nha_cua|túi đựng giày|túi giày;túi bảo quản giày
nha_cua|túi hút ẩm treo tủ|túi hút ẩm quần áo;túi hút ẩm;túi chống ẩm treo tủ
nha_cua|khăn tắm|khăn lau người;khăn choàng tắm
nha_cua|bộ phụ kiện nhà tắm|bộ đồ dùng nhà tắm
nha_cua|nắp thoát sàn|lưới lọc thoát sàn;nắp cống chống mùi;phễu thoát sàn;lưới lọc cống
nha_cua|giá treo khăn|kệ treo khăn;thanh treo khăn;móc treo khăn
nha_cua|khăn giấy|giấy rút;giấy ăn
nha_cua|kẹp phơi quần áo|kẹp phơi đồ;kẹp quần áo;kẹp phơi
nha_cua|hộp đựng bàn chải|hộp bàn chải;giá đựng bàn chải;kệ bàn chải;kệ đựng bàn chải
nha_cua|chổi quét bụi|chổi phủi bụi;chổi lông gà
nha_cua|khăn lau kính|giẻ lau kính
nha_cua|dụng cụ gạt kính|cây gạt kính;chổi gạt kính;gạt nước kính
nha_cua|hộp đựng đồ lót|hộp chia ngăn đồ lót;hộp đựng tất;hộp đựng vớ
nha_cua|túi bọc quần áo|túi bọc áo;túi bảo quản quần áo
nha_cua|giá phơi giày dép|móc phơi giày;giá phơi giày
nha_cua|cây lăn dính bụi|lăn dính bụi;con lăn dính bụi
tui|túi đeo chéo nữ|túi đeo chéo cho nữ; túi chéo nữ
tui|túi đeo chéo nam|túi chéo nam;túi đeo chéo cho nam
tui|túi xách nữ|túi xách tay nữ;túi nữ;túi đeo vai nữ;túi xách thời trang nữ
tui|túi du lịch|túi trống du lịch;túi xách du lịch;túi hành lý;túi đi du lịch
tui|túi tote nữ|túi tote;túi tote đi học
tui|vali kéo|vali du lịch;vali hành lý;vali xách tay
tui|túi laptop|túi đựng laptop;túi đựng máy tính
tui|túi đựng đồ cá nhân|túi đựng mỹ phẩm du lịch;túi vệ sinh cá nhân
tui|túi đeo vai nam|túi đeo vai cho nam
tui|túi xách nam|túi cầm tay nam;túi xách tay nam
tui|balo|ba lô;balo nam;balo nữ
tui|túi đựng giày du lịch|túi đựng giày
tui_treo|túi vải treo tường|túi vải treo;giỏ vải treo tường;túi canvas treo;túi vải bố treo;túi treo tường bằng vải
tui_treo|túi treo sau cửa|túi treo cửa;túi treo lưu trữ gắn sau cửa;túi đựng đồ sau cửa;túi lưu trữ treo trên cửa;túi đựng đồ treo cửa
tui_treo|túi treo đầu giường|túi treo giường;túi treo thành giường;giỏ treo đầu giường;giỏ treo thành giường;giỏ treo đồ đầu giường;túi treo cạnh giường
tui_treo|túi treo tủ quần áo|túi treo tủ;túi đựng đồ treo tủ;túi lưu trữ treo tủ;túi treo quần áo
tui_treo|túi lưới treo đựng đồ|túi lưới treo;túi lưới đựng đồ lót;túi lưới đựng tất;túi lưới đựng đồ;túi lưới đựng quần áo;túi lưới nhiều tầng
tui_treo|túi treo đựng đồ lót|túi treo đồ lót;túi treo đựng tất;túi đựng đồ lót treo;túi lưu trữ đồ lót treo
tui_treo|túi treo nhiều ngăn|túi treo đa tầng;túi treo nhiều tầng;túi treo nhiều lớp;túi treo 3 ngăn;túi treo 2 ngăn;túi treo 5 ngăn;túi treo lưu trữ 5 ngăn
tui_treo|túi treo đựng túi nilon|túi đựng túi nilon;túi đựng túi nilong;túi đựng bao nylon;túi đựng bao rác;túi treo đựng rác
tui_treo|túi treo bảo quản túi xách|túi treo đựng túi xách;túi treo túi xách;túi bảo quản túi xách treo
tui_treo|túi treo đựng điện thoại|túi treo điện thoại;túi đựng điện thoại treo tường;túi đựng điện thoại lớp học
tui_treo|túi treo đựng đồ gia dụng|túi treo đựng đồ;túi đựng đồ treo tường;túi treo tường;túi lưu trữ treo;túi treo lưu trữ;túi treo đồ;túi tổ chức treo;túi đựng đồ treo;túi treo đa năng;giỏ treo đựng đồ;giỏ treo đồ;giỏ đựng đồ treo tường
nha_bep|bình nước|bình đựng nước;bình uống nước;chai đựng nước;bình nước chạy bộ
nha_bep|ly uống nước|cốc uống nước;cốc đựng nước;ly đựng nước;ly shot;cốc shot
nha_bep|bộ dao bếp|bộ dao nhà bếp;bộ dao 5 món;bộ dao 6 món;bộ dao 7 món
nha_bep|dao gọt hoa quả|dao tỉa;dao gọt trái cây;dao gọt rau củ
nha_bep|bộ dụng cụ nấu ăn silicon|bộ dụng cụ nấu ăn bằng silicone;bộ muỗng silicon;bộ vá silicon
nha_bep|dụng cụ bào nạo rau củ|bộ nạo rau củ;dụng cụ bào củ quả;bộ bào rau củ;dụng cụ nạo củ quả;dụng cụ bào rau củ;dao bào rau củ;dao bào;dụng cụ nạo rau củ;dụng cụ thái rau củ;bào sợi;máy bào rau củ;dụng cụ cắt rau củ
nha_bep|kệ úp bát đĩa|kệ úp chén;kệ úp bát;giá úp bát;giá úp chén;kệ chén bát;kệ chén nhựa
nha_bep|đui bắt kem|đầu bắt kem;đui kem;đầu tạo hình kem
nha_bep|khuôn chiên trứng|khuôn rán trứng;khuôn trứng
nha_bep|cân nhà bếp|cân điện tử nhà bếp;cân thực phẩm;cân làm bánh;cân bếp;cân nhà bếp;cân điện tử mini;cân điện tử pha cà phê
nha_bep|cân đồng hồ|cân cơ học;cân lò xo
nha_bep|vỉ hấp inox|rổ hấp inox;rổ hấp;khay hấp inox;vỉ hấp
nha_bep|vung nồi|nắp nồi;nắp vung;nắp kính nồi
nha_bep|núm vung nồi|tay cầm vung;núm nắp nồi;núm vung
nha_bep|máy pha cà phê|máy pha cafe;máy pha espresso
nha_bep|bình lắc shaker|bình shaker;shaker pha chế;bình lắc pha chế
nha_bep|tô nhựa|bát tô nhựa;tô kèm muỗng
nha_bep|khay ăn dặm|khay ăn cho bé;khay ăn chia ngăn
nha_bep|tấm lót nồi gỗ|miếng lót nồi gỗ;lót nồi gỗ
nha_bep|miếng lót nồi|đế lót nồi;tấm lót nồi;lót nồi cách nhiệt
nha_bep|hộp đựng hành tỏi|hộp đựng hành;hộp bảo quản hành tỏi
nha_bep|hộp cơm điện|hộp ủ cơm cắm điện;hộp hâm nóng cơm;hộp cơm hâm nóng;cặp lồng điện
nha_bep|dụng cụ làm thịt viên|dụng cụ tạo viên thịt;kẹp làm thịt viên
nha_bep|thớt nhà bếp|thớt bếp;thớt thái;thớt cắt;thớt kháng khuẩn;thớt 2 mặt;thớt hai mặt;thớt chống trượt
nha_cua|bột tẩy lồng máy giặt|bột tẩy lồng máy;viên tẩy lồng máy;viên vệ sinh máy giặt
nha_cua|thùng lau nhà|xô lau nhà;thùng vắt lau nhà
nha_cua|dụng cụ thông cống|dụng cụ thông tắc;cây thông cống;que thông cống;dụng cụ thông bồn cầu;súng thông cống;pittong thông bồn cầu;pit tông thông bồn cầu;cây thông bồn cầu;dụng cụ gắp tóc
nha_cua|miếng tẩy cặn canxi|miếng chà cặn canxi;đá tẩy cặn canxi
nha_cua|thảm nhà tắm|thảm phòng tắm;thảm chống trượt nhà tắm;thảm chống trơn nhà tắm;thảm đá thấm nước;thảm silicon nhà tắm;thảm nhà vệ sinh;mat nhà vệ sinh;thảm diatomite
nha_cua|hộp đựng xà phòng|hộp xà phòng;khay xà phòng;khay đựng xà phòng;giá để xà phòng;kệ xà phòng;hộp đựng bánh xà phòng;kệ đựng xà phòng;khay đựng xà bông
nha_cua|nẹp dây điện|nẹp giữ dây điện;nẹp dây cáp;nẹp giữ dây mạng
nha_cua|móc treo quần áo|móc áo;móc phơi quần áo;móc phơi đồ;mắc áo;móc quần áo;móc nhôm quần áo;móc inox quần áo
nha_cua|tranh đồng hồ|đồng hồ tranh;đồng hồ tráng gương
nha_cua|khung ảnh|khung hình;khung tranh;khung đựng ảnh;khung để ảnh;khung giấy khen;khung bằng khen
nha_cua|giấy gói quà|giấy gói hoa;giấy bọc quà;giấy gói bó hoa;giấy lưới tuyết
nha_cua|tháp hoa sen trưng bày nước ngọt|tháp sen đựng nước;tháp sen trưng bày;tháp nước cúng
nha_cua|dây treo trang trí Tết|khánh treo trang trí tết;dây treo tết;dây treo phúc lộc
nha_cua|đèn lồng trang trí Tết|lồng đèn giấy;đèn lồng đỏ;đèn lồng giấy
nha_cua|túi bọc quần áo|túi bọc áo;túi bảo quản quần áo;bọc áo quần;túi chống bụi quần áo;vỏ che bụi quần áo
nha_cua|túi lưới tạo bọt|túi tạo bọt xà phòng;túi lưới tắm
nha_cua|kệ xe đẩy nhiều tầng|kệ xe đẩy;xe đẩy đựng đồ;kệ đẩy nhiều tầng
nha_cua|decal trang trí Tết|decal chúc mừng năm mới;decal tết;tem dán tết
nha_cua|tấm sequin trang trí|tấm sequin;phông sequin
nha_cua|gối công thái học|gối cổ vai gáy;gối ngủ công thái học
nha_cua|túi đựng chăn màn|túi đựng chăn ga;túi đựng chăn mền;túi đựng chăn màn
nha_cua|khăn ướt lau bếp|khăn ướt đa năng;khăn lau bếp ướt
nha_cua|rèm cửa|rèm may sẵn;rèm cửa sổ;màn cửa
nha_cua|túi thơm treo tủ|túi treo thơm;túi thơm tủ quần áo;túi thơm treo
nha_cua|túi phơi gối|túi phơi chăn;túi lưới phơi gối
tui|túi bao tử|túi đeo hông;túi đeo eo;túi thắt lưng
tui|túi thể thao|túi tập gym;túi trống thể thao;túi đựng đồ thể thao
tui|túi phụ kiện công nghệ|túi đựng dây cáp;túi đựng phụ kiện điện tử;túi đựng sạc
tui|dây đeo túi xách|dây đeo túi;dây đeo vai túi;dây đeo thay thế túi;túi dây đeo thay thế
tui|dây xích túi xách|dây xích túi;dây xích ví
tui|charm móc khóa treo túi|charm treo túi;charm túi xách;móc khóa treo túi
tui|túi đeo chéo nữ|túi đeo chéo cho nữ;túi chéo nữ;ví đeo chéo nữ;túi sách đeo chéo nữ
tui_treo|túi lưới treo đựng đồ|túi lưới treo;túi lưới đựng đồ lót;túi lưới đựng tất;túi lưới đựng đồ;túi lưới đựng quần áo;túi lưới nhiều tầng;túi lưới đựng rau quả;túi lưới polyester treo;túi lưới đựng đa năng
tui_treo|túi treo đựng túi nilon|túi đựng túi nilon;túi đựng túi nilong;túi đựng bao nylon;túi đựng bao rác;túi treo đựng rác;túi đựng bao nilon;túi đựng bao ny lon
tui_treo|túi vải treo tường|túi vải treo;giỏ vải treo tường;túi canvas treo;túi vải bố treo;túi treo tường bằng vải;giỏ treo tường bằng vải;túi vải canvas nhiều ngăn treo tường
tui_treo|túi treo bảo quản túi xách|túi treo đựng túi xách;túi treo túi xách;túi bảo quản túi xách treo;túi bảo quản túi xách chống bụi
tui_treo|túi treo đầu giường|túi treo giường;túi treo thành giường;giỏ treo đầu giường;giỏ treo thành giường;giỏ treo đồ đầu giường;túi treo cạnh giường;túi bảo quản móc đầu giường;giỏ treo dưới bàn và đầu giường
tui_treo|túi treo đựng đồ gia dụng|túi treo đựng đồ;túi đựng đồ treo tường;túi treo tường;túi lưu trữ treo;túi treo lưu trữ;túi treo đồ;túi tổ chức treo;túi đựng đồ treo;túi treo đa năng;giỏ treo đựng đồ;giỏ treo đồ;giỏ đựng đồ treo tường;giỏ treo tường ba tầng;giỏ treo tường bằng vải
'''
# Do not use generic aliases to overstate material-specific clusters. Canonical names retain old groups.
old={x['keyword']:x for x in C}; defs={k:(v['group'],[k]) for k,v in old.items()}
for line in raw.strip().splitlines():
 g,k,a=line.split('|'); defs[k]=(g,list(dict.fromkeys(defs.get(k,(g,[k]))[1]+[x.strip() for x in a.split(';') if x.strip()])))
# Map some generic names to appropriate new canonical types instead of mislabeling e.g. generic vacuum cup as inox.
for k,new in [('bình giữ nhiệt inox','bình giữ nhiệt'),('ly giữ nhiệt inox','ly giữ nhiệt'),('cân tiểu ly điện tử','cân nhà bếp'),('bộ bát đĩa sứ','bát đĩa sứ'),('cây lau nhà tự vắt','cây lau nhà'),('cọ bồn cầu silicon','cọ bồn cầu'),('kệ nhà tắm dán tường','kệ nhà tắm'),('giỏ đựng quần áo gấp gọn','giỏ đựng quần áo')]:
 g,aa=defs[k];defs[k]=(g,[k]);defs[new]=(g,list(dict.fromkeys(defs.get(new,(g,[new]))[1]+[a for a in aa[1:] if a!=new])))
# preserve old query targets, reuse existing generic searches where semantically appropriate
reuse={'túi treo đựng đồ gia dụng':'túi treo đựng đồ','kệ nhà tắm':'kệ nhà tắm','bình giữ nhiệt':'bình giữ nhiệt','ly giữ nhiệt':'ly giữ nhiệt','giỏ đựng quần áo':'giỏ đựng quần áo','kệ giày dép':'kệ giày dép'}
# title matching only; rank by specificity and position, avoid incidental late matches.
# Vietnamese accents normalized, punctuation stripped, match whole phrases.
index=collections.defaultdict(list)
for k,(g,aa) in defs.items():
 for a in aa:
  n=norm(a); index[n.split()[0]].append((n,k,g,len(n.split()),a))
oldmap={i:x['keyword'] for x in C for i in x['product_ids']}; byid={x['product_id']:x for x in P}; oldids=set(oldmap)
members=collections.defaultdict(list); assignments=[]; pending=[]; conflicts=[]
# existing labels are retained (not independently certified)
for p in P:
 i=p['product_id'];groups=set(s['group'] for s in p['sources']); title=norm(p['title']); words=title.split(); matches=[]
 for pos,w in enumerate(words):
  if pos>45:break
  for n,k,g,l,a in index.get(w,[]):
   if g not in groups:continue
   if words[pos:pos+l]!=n.split():continue
   # weak lone 'balo' etc permitted only near start
   if l<2 and pos>6:continue
   if g=='tui_treo':
    # Require storage/hanging context, exclude obvious unrelated items.
    if not re.search(r'\b(treo|moc|gan tuong|dan tuong)\b',title):continue
    if re.search(r'\b(xe may|o to|xe hoi|tui deo cheo|tui xach nu|tui hut am)\b',title) and pos>3:continue
   score=l*2.2-min(pos,35)*.24+(1.1 if g=='tui_treo' else 0)+(0.3 if a==k else 0)
   matches.append((score,-pos,l,k,a))
 matches.sort(reverse=True)
 if i in oldmap:
  k=oldmap[i]; method='legacy'; ev=None
 elif matches and matches[0][0]>=2.5:
  score,negpos,l,k,ev=matches[0]; method='title_rule'
  # same score for conflicting product types, or target phrase too late: review
  rival=next((m for m in matches[1:] if m[3]!=k),None)
  if (-negpos>22 and l<=3) or (rival and score-rival[0]<.35 and rival[3]!=k and defs[rival[3]][0]!=defs[k][0]):
   pending.append(dict(product_id=i,title=p['title'],groups=sorted(groups),reason='ambiguous_title',candidate_keywords=list(dict.fromkeys(m[3] for m in matches))[:5])); continue
 else:
  pending.append(dict(product_id=i,title=p['title'],groups=sorted(groups),reason='no_clear_phrase',candidate_keywords=[])); continue
 members[k].append(i); assignments.append(dict(product_id=i,keyword=k,group=defs[k][0],method=method,evidence=ev,status='unreviewed'))
# New one-off clusters not auto-query; leave in review, to limit sparse/unreliable searches.
small={k for k,v in members.items() if k not in old and len(v)<2}
for a in assignments[:]:
 if a['keyword'] in small:
  p=byid[a['product_id']];pending.append(dict(product_id=a['product_id'],title=p['title'],groups=sorted({s['group'] for s in p['sources']}),reason='singleton_new_cluster',candidate_keywords=[a['keyword']]))
assignments=[a for a in assignments if a['keyword'] not in small]
for k in small:del members[k]
# rebuild old schema using updated data; keep 341 old cluster labels.
def price(p):
 try:return int(float(p['price_vnd']))
 except (ValueError,TypeError):return None
clusters=[]
for k,ids in members.items():
 rows=[byid[i] for i in ids]; rows.sort(key=lambda x:(x.get('sold_count') or 0),reverse=True); sales=[x.get('sold_count') or 0 for x in rows]; prices=[price(x) for x in rows]; prices=[x for x in prices if x is not None];
 clusters.append(dict(keyword=k,group=defs[k][0],listing_count=len(ids),seller_count=len({x['seller_id'] for x in rows if x.get('seller_id')}),sold_count_sum=sum(sales),sold_count_max=max(sales),listings_with_sales=sum(x>0 for x in sales),median_price_vnd=statistics.median(prices) if prices else None,product_ids=[x['product_id'] for x in rows],representative_products=[{f:x.get(f) for f in ['product_id','title','price_vnd','sold_count','shop_name','image_url','product_url']} for x in rows[:3]]))
clusters.sort(key=lambda x:(-x['sold_count_sum'],x['keyword'])); cmap={x['keyword']:x for x in clusters}
plan={x['keyword']:dict(x,target_keywords=list(x['target_keywords'])) for x in F}; oldq=set(plan); oldtargets={t for x in F for t in x['target_keywords']}
for k in cmap.keys()-oldtargets:
 q=reuse.get(k,k); q=q if q in oldq else k
 if q not in plan:plan[q]=dict(keyword=q,target_keywords=[],groups=[],product_ids=[],group=cmap[k]['group'])
 plan[q]['target_keywords'].append(k)
for x in plan.values():
 x['target_keywords']=list(dict.fromkeys(x['target_keywords'])); x['product_ids']=list(dict.fromkeys(i for t in x['target_keywords'] for i in cmap[t]['product_ids']));x['groups']=list(dict.fromkeys(cmap[t]['group'] for t in x['target_keywords']));x['group']=x['groups'][0]
newplan=sorted([v for k,v in plan.items() if k not in oldq],key=lambda x:(-len(x['product_ids']),x['keyword'])); full=[plan[x['keyword']] for x in F]+newplan
assert len(assignments)+len(pending)==len(P)==len(set(a['product_id'] for a in assignments)|set(a['product_id'] for a in pending))
assert len(oldmap)==sum(a['method']=='legacy' for a in assignments);assert {t for x in full for t in x['target_keywords']}==set(cmap)
assert len(set(x['keyword'] for x in full))==len(full)
# partition new queries vs old incomplete, don't re-query complete ones incl no ads
rmap={x['keyword']:x for x in R}; retry=[plan[x['keyword']] for x in R if x['status']!='complete'];
stat=dict(products=len(P),old_clusters=len(C),old_queries=len(F),old_assigned=len(oldmap),assigned=len(assignments),new_assignments=len(assignments)-len(oldmap),review=len(pending),new_clusters=len(cmap)-len(old),clusters=len(cmap),new_queries=len(newplan),queries_total=len(full),old_incomplete_queries=len(retry),old_query_status=dict(collections.Counter(x['status'] for x in R)),assigned_by_group=dict(collections.Counter(a['group'] for a in assignments)),review_reasons=dict(collections.Counter(x['reason'] for x in pending)),new_query_products=len({i for x in newplan for i in x['product_ids']}),matching_verified=False,notes='Rule-based title candidates, legacy membership preserved; no image/description verification; review not discarded.')
print(json.dumps(stat,ensure_ascii=False,indent=2)); print('TOP new',[(x['keyword'],len(x['product_ids'])) for x in newplan[:35]])
print('PENDING sample');print('\n'.join(x['title'] for x in pending[::max(1,len(pending)//40)][:40]))
out=args.output;out.mkdir(parents=True,exist_ok=True)
for name,obj in [('product_keywords_updated.json',clusters),('facebook_search_plan_full.json',full),('facebook_search_plan_new.json',newplan),('facebook_search_plan_retry_old.json',retry),('product_keyword_assignments_updated.json',assignments),('products_need_review.json',pending),('summary.json',stat)]:
 (out/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
