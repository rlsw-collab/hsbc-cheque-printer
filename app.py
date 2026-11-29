import io
import os
import textwrap
from datetime import date, datetime
import requests
import streamlit as st
from num2words import num2words
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.cidfonts import UnicodeCIDFont

st.set_page_config(page_title="HSBC 支票列印系統", page_icon="🧾", layout="centered")


# ================= 註冊嵌入式中文字型 (徹底解決怪字亂碼) =================
def get_chinese_font_name() -> str:
    font_candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "C:/Windows/Fonts/msjh.ttc",
    ]
    for path in font_candidates:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("CustomCJK", path, subfontIndex=0))
                return "CustomCJK"
            except Exception:
                pass
    pdfmetrics.registerFont(UnicodeCIDFont("MSung-Light"))
    return "MSung-Light"


CJK_FONT = get_chinese_font_name()

# ================= JSONBin.io API 設定 =================
BIN_ID = st.secrets.get("JSONBIN_BIN_ID", "")
API_KEY = st.secrets.get("JSONBIN_API_KEY", "")
JSONBIN_URL = f"https://api.jsonbin.io/v3/b/{BIN_ID}"
HEADERS = {
    "Content-Type": "application/json",
    "X-Master-Key": API_KEY
}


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


def draw_cheque_pdf(
    payee: str,
    cheque_date: date,
    amount: float,
    amount_words: str,
    back_notes: str,
    cheque_w_mm: float,
    cheque_h_mm: float,
    offset_x_mm: float,
    offset_y_mm: float,
    draw_crossing: bool
) -> bytes:
    """
    生成配合 Brother 紙匣直放 (82mm x 158mm) 的列印 PDF：
    - 第 1 頁：支票正面（抬頭、日期、銀碼）
    - 第 2 頁：支票背面（補充資料，如有填寫）
    """
    buffer = io.BytesIO()
    page_w = cheque_h_mm * mm
    page_h = cheque_w_mm * mm
    c = canvas.Canvas(buffer, pagesize=(page_w, page_h))

    def set_pos(x_mm: float, y_mm: float):
        final_x = (x_mm + offset_x_mm) * mm
        final_y = -(y_mm + offset_y_mm) * mm
        return final_x, final_y

    # ================= 第 1 頁：支票正面 =================
    c.saveState()
    c.translate(page_w, page_h)
    c.rotate(-90)

    # 1. 日期 (DD  MM  YYYY)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(*set_pos(111, 25), f"{cheque_date.day:02d}")
    c.drawString(*set_pos(121, 25), f"{cheque_date.month:02d}")
    c.drawString(*set_pos(132, 25), f"{cheque_date.year}")

    # 2. 抬頭 (Pay) - 使用嵌入式中文字型
    c.setFont(CJK_FONT, 12)
    c.drawString(*set_pos(22, 32), payee)

    # 3. 英文銀碼 (收窄第一行至 36 字元，防止撞到右邊 HK$ 銀碼)
    c.setFont("Helvetica-Bold", 9.5)
    wrapped_lines = textwrap.wrap(amount_words, width=36)
    if len(wrapped_lines) >= 1:
        c.drawString(*set_pos(24, 41), wrapped_lines[0])
    if len(wrapped_lines) >= 2:
        c.drawString(*set_pos(14, 49), " ".join(wrapped_lines[1:]))

    # 4. 數字銀碼 (HK$)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(*set_pos(107, 41), f"***{amount:,.2f}")

    # 5. 額外劃線
    if draw_crossing:
        c.setLineWidth(1)
        c.line(*set_pos(5, 18), *set_pos(22, 3))
        c.line(*set_pos(8, 20), *set_pos(25, 5))

    c.restoreState()
    c.showPage()

    # ================= 第 2 頁：支票背面（如有補充資料） =================
    if back_notes.strip():
        c.saveState()
        c.translate(page_w, page_h)
        c.rotate(-90)

        c.setFont(CJK_FONT, 11)
        lines = back_notes.splitlines()
        for idx, line in enumerate(lines):
            c.drawString(*set_pos(82, 24 + idx * 6.5), line)

        c.restoreState()
        c.showPage()

    c.save()
    buffer.seek(0)
    return buffer.getvalue()


# ================= Sidebar：JSONBin 紀錄庫與微調 =================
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
            f"{r['label']} [{r['date']}]": idx
            for idx, r in enumerate(st.session_state.records)
        }
        selected_label = st.selectbox(
            "選擇已儲存的紀錄：",
            options=list(record_options.keys())
        )
        selected_idx = record_options[selected_label]

        col_load, col_del = st.columns(2)
        with col_load:
            if st.button("📥 載入", use_container_width=True):
                rec = st.session_state.records[selected_idx]
                st.session_state.form_payee = rec.get("payee", "")
                try:
                    st.session_state.form_date = date.fromisoformat(rec.get("date", str(date.today())))
                except ValueError:
                    st.session_state.form_date = date.today()
                st.session_state.form_amount = float(rec.get("amount", 0.0))
                st.session_state.form_back_notes = rec.get("back_notes", "")
                st.session_state.form_crossing = bool(rec.get("draw_crossing", False))
                st.rerun()

        with col_del:
            if st.button("🗑️ 刪除", use_container_width=True):
                st.session_state.records.pop(selected_idx)
                save_records_to_jsonbin(st.session_state.records)
                st.rerun()
    else:
        st.caption("雲端紀錄庫目前為空。")

    st.divider()
    st.header("⚙️ 紙張與列印微調 (mm)")
    cheque_w = st.number_input("支票總長度 (mm)", value=158.0, step=0.5)
    cheque_h = st.number_input("支票總高度 (mm)", value=82.0, step=0.5)
    offset_x = st.number_input("左右微調 X (+向右 / -向左)", value=0.0, step=0.5)
    offset_y = st.number_input("上下微調 Y (+向下 / -向上)", value=0.0, step=0.5)


# ================= 主畫面 =================
st.title("🧾 HSBC 支票列印助手")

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

# Save 到 JSONBin 雲端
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
            display_label = custom_tag.strip() if custom_tag.strip() else f"{payee or '無抬頭'} (${amount:,.2f})"
            new_record = {
                "id": f"rec_{datetime.now().strftime('%Y%m%d%H%M%S%f')}",
                "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "label": display_label,
                "payee": payee,
                "date": cheque_date.isoformat(),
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
    "🖨️ **Brother 紙匣放紙提示**：\n"
    "- **列印第 1 頁（正面）**：支票**正面朝下**，**左邊（支票號碼端）朝入紙口**放入。\n"
    "- **列印第 2 頁（背面）**：支票**背面朝下（正面朝上）**，**左邊（QR Code 端）朝入紙口**放入。"
)

pdf_bytes = draw_cheque_pdf(
    payee=payee,
    cheque_date=cheque_date,
    amount=amount,
    amount_words=amount_words,
    back_notes=back_notes,
    cheque_w_mm=cheque_w,
    cheque_h_mm=cheque_h,
    offset_x_mm=offset_x,
    offset_y_mm=offset_y,
    draw_crossing=draw_crossing
)

st.download_button(
    label="📥 下載列印用 PDF（第 1 頁正面 ＋ 第 2 頁背面）",
    data=pdf_bytes,
    file_name=f"hsbc_cheque_{cheque_date}.pdf",
    mime="application/pdf",
    type="primary",
    use_container_width=True
)
