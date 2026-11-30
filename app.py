import io
import os
import textwrap
from datetime import date, datetime
import requests
import streamlit as st
from num2words import num2words
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

st.set_page_config(page_title="支票列印系統", page_icon="🧾", layout="centered")

# =====================================================================
# 📏 支票欄位毫米座標與字體設定表 (全部以「支票左上角 = (0, 0)」為起點，單位：mm)
#    X = 由支票「最左邊」向右量度 (mm)
#    Y = 由支票「最頂邊」向下量度 (mm)
# =====================================================================
COORDS_MM = {
    # 1. 支票實體尺寸
    "cheque_width": 163.0,         # 支票總長度 (mm)
    "cheque_height": 72.0,         # 支票總高度 (mm)

    # 2. 日期 (DD  MM  YYYY)
    "date_day":   (117.0, 16.0),   # 日 (DD)
    "date_month": (127.0, 16.0),   # 月 (MM)
    "date_year":  (138.0, 16.0),   # 年 (YYYY)

    # 3. 抬頭 (Pay / 祈付)
    "payee":      (17.0,  23.5),

    # 4. 英文大寫銀碼 (兩行)
    "words_line1": (24.0, 33.0),   # 第一行
    "words_line2": (24.0, 43.0),   # 第二行

    # 5. 數字銀碼 (HK$ ***)
    "amount_num": (120.0, 35.5),

    # 6. 左上角雙劃線起點與終點
    "cross_line1_start": (5.0, 18.0),
    "cross_line1_end":   (22.0, 3.0),
    "cross_line2_start": (8.0, 20.0),
    "cross_line2_end":   (25.0, 5.0),

    # 7. 支票背面補充資料 (第 2 頁)
    "back_start": (100.0, 20.0),   # 背面第一行起點 (X, Y)
    "back_line_spacing": 6.5,      # 背面每行行距 (mm)
}

FONT_SIZES = {
    "date": 14,          # 日期字體大小
    "payee": 14,         # 抬頭字體大小
    "words": 14,         # 英文大寫銀碼大小
    "words_wrap": 26,    # 英文大寫第一行最多字元數（字體大時設細少少避免撞框）
    "amount_num": 14,    # 數字銀碼大小
    "back_notes": 14,    # 背面補充資料大小
    "guide_text": 8,     # 鎅坑輔助線提示文字大小
}
# =====================================================================


# ================= 密碼登入驗證 =================
def check_password() -> bool:
    if st.session_state.get("authenticated", False):
        return True

    st.title("🔒 支票列印系統")
    pwd = st.text_input("請輸入存取密碼：", type="password", placeholder="輸入密碼後按 Enter")
    if st.button("登入", type="primary"):
        expected_pwd = st.secrets.get("APP_PASSWORD", "ck021018")
        if pwd == expected_pwd:
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            st.error("❌ 密碼錯誤，請重試。")
    return False


if not check_password():
    st.stop()


# ================= 直接從 Google Fonts 下載並快取繁體 TTF 字型 =================
@st.cache_resource
def load_cjk_font() -> str:
    font_path = "/tmp/NotoSansTC-Regular.ttf"
    if not os.path.exists(font_path):
        url = "https://github.com/google/fonts/raw/main/ofl/notosanstc/NotoSansTC%5Bwght%5D.ttf"
        res = requests.get(url, timeout=15)
        res.raise_for_status()
        with open(font_path, "wb") as f:
            f.write(res.content)
    pdfmetrics.registerFont(TTFont("NotoSansTC", font_path))
    return "NotoSansTC"


CJK_FONT = load_cjk_font()

# ================= JSONBin.io API 設定 =================
BIN_ID = st.secrets.get("JSONBIN_BIN_ID", "")
API_KEY = st.secrets.get("JSONBIN_API_KEY", "")
JSONBIN_URL = f"https://api.jsonbin.io/v3/b/{BIN_ID}"
HEADERS = {
    "Content-Type": "application/json",
    "X-Master-Key": API_KEY
}


def parse_safe_date(raw_date) -> date:
    """安全解析 JSONBin 儲存的日期字串，避免格式差異導致退回今日"""
    if isinstance(raw_date, date) and not isinstance(raw_date, datetime):
        return raw_date
    if isinstance(raw_date, datetime):
        return raw_date.date()
    if isinstance(raw_date, str) and len(raw_date.strip()) >= 10:
        try:
            return date.fromisoformat(raw_date.strip()[:10])
        except ValueError:
            pass
    return date.today()


def load_records_from_jsonbin() -> list:
    if not BIN_ID or not API_KEY:
        return []
    try:
        res = requests.get(f"{JSONBIN_URL}/latest", headers=HEADERS, timeout=8)
        if res.status_code == 200:
            data = res.json().get("record", {})
            if isinstance(data, dict) and isinstance(data.get("records"), list):
                return data["records"]
            elif isinstance(data, list):
                return data
        else:
            st.sidebar.error(f"JSONBin 讀取錯誤 ({res.status_code})")
    except Exception as e:
        st.sidebar.error(f"連線 JSONBin 失敗：{e}")
    return []


def save_records_to_jsonbin(records: list) -> bool:
    if not BIN_ID or not API_KEY:
        st.warning("尚未設定 JSONBin Secrets，資料只暫存於本次瀏覽階段。")
        return False
    try:
        res = requests.put(
            JSONBIN_URL,
            json={"records": records},
            headers=HEADERS,
            timeout=8
        )
        if res.status_code == 200:
            return True
        else:
            st.error(f"JSONBin 儲存失敗 ({res.status_code})：{res.text}")
            return False
    except Exception as e:
        st.error(f"連線 JSONBin 失敗：{e}")
        return False


if "records" not in st.session_state:
    st.session_state.records = load_records_from_jsonbin()

for key, default_val in {
    "form_payee": "",
    "form_date": date.today(),
    "form_amount": 0.0,
    "form_back_notes": "",
    "form_crossing": False,
}.items():
    if key not in st.session_state:
        st.session_state[key] = default_val


def apply_loaded_record(rec: dict):
    """Callback：在元件渲染前把 JSONBin 紀錄寫入 session_state"""
    st.session_state["form_payee"] = str(rec.get("payee", ""))
    st.session_state["form_date"] = parse_safe_date(rec.get("date"))
    st.session_state["form_amount"] = float(rec.get("amount", 0.0))
    st.session_state["form_back_notes"] = str(rec.get("back_notes", ""))
    st.session_state["form_crossing"] = bool(rec.get("draw_crossing", False))


def amount_to_cheque_words(amount: float) -> str:
    """將阿拉伯數字銀碼轉換為香港支票英文大寫格式"""
    if amount <= 0:
        return ""
    dollars = int(amount)
    cents = round((amount - dollars) * 100)

    if cents == 100:
        dollars += 1
        cents = 0

    dollar_words = num2words(dollars, lang="en").replace(",", "").replace("-", " ").title()
    dollar_words = " ".join(w.capitalize() for w in dollar_words.split())

    if cents > 0:
        cent_words = num2words(cents, lang="en").replace("-", " ").title()
        cent_words = " ".join(w.capitalize() for w in cent_words.split())
        return f"{dollar_words} Dollars And Cents {cent_words} Only"
    else:
        return f"{dollar_words} Dollars Only"


def draw_slot_guide(c: canvas.Canvas, slot_left_mm: float, slot_top_mm: float, cheque_w_mm: float, cheque_h_mm: float, page_h_pt: float):
    """在 A4 紙上繪製支票外框與四角 45 度鎅坑輔助線"""
    c.saveState()
    c.setStrokeColorRGB(0.65, 0.65, 0.65)
    c.setLineWidth(0.6)
    c.setDash(3, 3)

    box_x = slot_left_mm * mm
    box_y = page_h_pt - (slot_top_mm + cheque_h_mm) * mm
    c.rect(box_x, box_y, cheque_w_mm * mm, cheque_h_mm * mm, stroke=1, fill=0)

    c.setDash()
    c.setStrokeColorRGB(0.2, 0.2, 0.2)
    c.setLineWidth(1.0)
    cut_offset = 4 * mm
    cut_len = 11 * mm

    c.line(box_x - cut_offset, box_y + cheque_h_mm * mm - cut_len, box_x + cut_len, box_y + cheque_h_mm * mm + cut_offset)
    c.line(box_x + cheque_w_mm * mm - cut_len, box_y + cheque_h_mm * mm + cut_offset, box_x + cheque_w_mm * mm + cut_offset, box_y + cheque_h_mm * mm - cut_len)
    c.line(box_x - cut_offset, box_y + cut_len, box_x + cut_len, box_y - cut_offset)
    c.line(box_x + cheque_w_mm * mm - cut_len, box_y - cut_offset, box_x + cheque_w_mm * mm + cut_offset, box_y + cut_len)

    c.setFont(CJK_FONT, FONT_SIZES["guide_text"])
    c.setFillColorRGB(0.45, 0.45, 0.45)
    c.drawString(box_x, box_y - 5 * mm, "▲ 沿四個角實線各鎅一條斜坑，將支票四角插入（確保頂邊兩角壓在 A4 紙底層防卡紙）")
    c.restoreState()


def draw_cheque_pdf(
    payee: str,
    cheque_date: date,
    amount: float,
    amount_words: str,
    back_notes: str,
    cheque_w_mm: float,
    cheque_h_mm: float,
    slot_left_mm: float,
    slot_top_mm: float,
    offset_x_mm: float,
    offset_y_mm: float,
    draw_crossing: bool,
    print_guide: bool
) -> bytes:
    """直接讀取頂部 COORDS_MM 與 FONT_SIZES 字典繪製支票 PDF"""
    buffer = io.BytesIO()
    page_w, page_h = A4
    c = canvas.Canvas(buffer, pagesize=A4)

    def pos_mm(coord_tuple: tuple[float, float], extra_y_mm: float = 0.0):
        x_mm, y_mm = coord_tuple
        abs_x = (slot_left_mm + x_mm + offset_x_mm) * mm
        abs_y = page_h - ((slot_top_mm + y_mm + extra_y_mm + offset_y_mm) * mm)
        return abs_x, abs_y

    # ================= 第 1 頁：支票正面 =================
    if print_guide:
        draw_slot_guide(c, slot_left_mm, slot_top_mm, cheque_w_mm, cheque_h_mm, page_h)

    # 1. 日期
    c.setFont(CJK_FONT, FONT_SIZES["date"])
    c.drawString(*pos_mm(COORDS_MM["date_day"]),   f"{cheque_date.day:02d}")
    c.drawString(*pos_mm(COORDS_MM["date_month"]), f"{cheque_date.month:02d}")
    c.drawString(*pos_mm(COORDS_MM["date_year"]),  f"{cheque_date.year}")

    # 2. 抬頭
    c.setFont(CJK_FONT, FONT_SIZES["payee"])
    c.drawString(*pos_mm(COORDS_MM["payee"]), payee)

    # 3. 英文銀碼
    c.setFont(CJK_FONT, FONT_SIZES["words"])
    wrapped_lines = textwrap.wrap(amount_words, width=FONT_SIZES["words_wrap"])
    if len(wrapped_lines) >= 1:
        c.drawString(*pos_mm(COORDS_MM["words_line1"]), wrapped_lines[0])
    if len(wrapped_lines) >= 2:
        c.drawString(*pos_mm(COORDS_MM["words_line2"]), " ".join(wrapped_lines[1:]))

    # 4. 數字銀碼
    c.setFont(CJK_FONT, FONT_SIZES["amount_num"])
    c.drawString(*pos_mm(COORDS_MM["amount_num"]), f"***{amount:,.2f}")

    # 5. 左上角雙劃線
    if draw_crossing:
        c.setLineWidth(1)
        c.line(*pos_mm(COORDS_MM["cross_line1_start"]), *pos_mm(COORDS_MM["cross_line1_end"]))
        c.line(*pos_mm(COORDS_MM["cross_line2_start"]), *pos_mm(COORDS_MM["cross_line2_end"]))

    c.showPage()

    # ================= 第 2 頁：支票背面 =================
    if back_notes.strip():
        if print_guide:
            draw_slot_guide(c, slot_left_mm, slot_top_mm, cheque_w_mm, cheque_h_mm, page_h)

        c.setFont(CJK_FONT, FONT_SIZES["back_notes"])
        for idx, line in enumerate(back_notes.splitlines()):
            c.drawString(
                *pos_mm(COORDS_MM["back_start"], extra_y_mm=idx * COORDS_MM["back_line_spacing"]),
                line
            )

        c.showPage()

    c.save()
    buffer.seek(0)
    return buffer.getvalue()


# ================= Sidebar：JSONBin 紀錄庫與 A4 插槽微調 =================
with st.sidebar:
    st.header("☁️ JSONBin 支票紀錄庫")

    if not BIN_ID or not API_KEY:
        st.warning("⚠️ 未檢測到 `JSONBIN_BIN_ID` 或 `JSONBIN_API_KEY`，請於 Streamlit Secrets 設定。")
    else:
        if st.button("🔄 從雲端重新同步紀錄", use_container_width=True):
            st.session_state.records = load_records_from_jsonbin()
            st.rerun()

    if st.session_state.records:
        record_options = {
            f"{r.get('label', '未命名')} [{str(r.get('date', ''))[:10]}]": idx
            for idx, r in enumerate(st.session_state.records)
        }
        selected_label = st.selectbox(
            "選擇已儲存的紀錄：",
            options=list(record_options.keys())
        )
        selected_idx = record_options[selected_label]

        col_load, col_del = st.columns(2)
        with col_load:
            st.button(
                "📥 載入",
                use_container_width=True,
                on_click=apply_loaded_record,
                args=(st.session_state.records[selected_idx],)
            )

        with col_del:
            if st.button("🗑️ 刪除", use_container_width=True):
                st.session_state.records.pop(selected_idx)
                save_records_to_jsonbin(st.session_state.records)
                st.rerun()
    else:
        st.caption("雲端紀錄庫目前為空。")

    st.divider()
    st.header("📐 A4 載體插槽設定 (mm)")
    print_guide = st.checkbox("印出 A4 鎅坑定位線（製作載體紙時勾選）", value=False)
    cheque_w = st.number_input("支票總長度 (mm)", value=COORDS_MM["cheque_width"], step=0.5)
    cheque_h = st.number_input("支票總高度 (mm)", value=COORDS_MM["cheque_height"], step=0.5)
    slot_left = st.number_input("插槽距離 A4 左邊 (mm)", value=26.0, step=0.5)
    slot_top = st.number_input("插槽距離 A4 頂邊 (mm)", value=20.0, step=0.5)

    st.divider()
    st.header("⚙️ 整體文字細部微調 (mm)")
    offset_x = st.number_input("整體左右微調 X (+向右 / -向左)", value=0.0, step=0.5)
    offset_y = st.number_input("整體上下微調 Y (+向下 / -向上)", value=0.0, step=0.5)

    st.divider()
    if st.button("🚪 登出鎖定", use_container_width=True):
        st.session_state["authenticated"] = False
        st.rerun()


# ================= 主畫面 =================
st.title("🧾 支票列印助手 (A4 載體版)")

col1, col2 = st.columns([2, 1])
with col1:
    payee = st.text_input("抬頭 (Pay / 祈付)", key="form_payee", placeholder="例如：萬景旅遊汽車有限公司")
with col2:
    cheque_date = st.date_input("支票日期", key="form_date")

amount = st.number_input("銀碼 (HK$)", min_value=0.0, step=10.0, format="%.2f", key="form_amount")
auto_words = amount_to_cheque_words(amount)
amount_words = st.text_input("英文大寫銀碼（自動轉換，可手動修改）", value=auto_words)

back_notes = st.text_area(
    "背面補充資料（會自動生成為 PDF 第 2 頁）",
    key="form_back_notes",
    height=90,
    placeholder="例如：\n李鎧桐\n3A (11)\nNo: 97242293"
)

draw_crossing = st.checkbox("額外加印左上角雙劃線", key="form_crossing")

save_col1, save_col2 = st.columns([2, 1])
with save_col1:
    custom_tag = st.text_input(
        "紀錄備註名稱（留空則自動用「抬頭 + 銀碼」）",
        placeholder="例如：Hazel School Bus"
    )
with save_col2:
    st.write("")
    st.write("")
    if st.button("☁️ 儲存到 JSONBin", use_container_width=True):
        if not payee and not back_notes:
            st.warning("請先填寫抬頭或背面資料再儲存。")
        else:
            current_date = parse_safe_date(st.session_state.get("form_date", cheque_date))
            display_label = custom_tag.strip() if custom_tag.strip() else f"{payee or '無抬頭'} (${amount:,.2f})"
            new_record = {
                "id": f"rec_{datetime.now().strftime('%Y%m%d%H%M%S%f')}",
                "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "label": display_label,
                "payee": payee,
                "date": current_date.strftime("%Y-%m-%d"),
                "amount": amount,
                "back_notes": back_notes,
                "draw_crossing": draw_crossing
            }
            st.session_state.records.insert(0, new_record)
            if save_records_to_jsonbin(st.session_state.records):
                st.success(f"已同步儲存「{display_label}」到 JSONBin！")
                st.rerun()

st.divider()

st.info(
    "🖨️ **Brother 底部紙匣放紙指引（設回標準 A4 紙張）**：\n"
    "- **第 1 步（製作載體紙）**：在左側邊欄勾選「印出 A4 鎅坑定位線」，先印一張空白 A4 紙，沿四角斜線鎅坑並壓平角位。\n"
    "- **第 2 步（印正面）**：將支票**正面朝上**插入 A4 載體紙，整張 A4 **正面朝下、頂部（支票端）朝入紙口**放入紙匣列印第 1 頁。\n"
    "- **第 3 步（印背面）**：將支票翻轉為**背面朝上**插好，整張 A4 **正面朝下、頂部朝入紙口**放入紙匣列印第 2 頁。"
)

active_cheque_date = parse_safe_date(st.session_state.get("form_date", cheque_date))

pdf_bytes = draw_cheque_pdf(
    payee=payee,
    cheque_date=active_cheque_date,
    amount=amount,
    amount_words=amount_words,
    back_notes=back_notes,
    cheque_w_mm=cheque_w,
    cheque_h_mm=cheque_h,
    slot_left_mm=slot_left,
    slot_top_mm=slot_top,
    offset_x_mm=offset_x,
    offset_y_mm=offset_y,
    draw_crossing=draw_crossing,
    print_guide=print_guide
)

st.download_button(
    label="📥 下載 A4 列印用 PDF（第 1 頁正面 ＋ 第 2 頁背面）",
    data=pdf_bytes,
    file_name=f"cheque_A4_{active_cheque_date}.pdf",
    mime="application/pdf",
    type="primary",
    use_container_width=True
)
