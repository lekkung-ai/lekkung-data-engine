# lekkung-core (`packages/core`)

โค้ดส่วนกลางของระบบหุ้นไทย (data_engine, group-rotation, MCP) · เริ่มที่ RS Rating

| ฟังก์ชัน | มาจาก |
|---|---|
| `lekkung_core.rs.rs_raw`, `rs_ratings` | `tools/core/rs_score.py` (คำต่อคำ) |
| `lekkung_core.rs.rs_rating_history` | `tools/scanner/scan_rs7.py` (คำต่อคำ) |
| `lekkung_core.rs.group_rank` | ใหม่ (RS กลุ่มแบบ median, สมาชิก ≥ 2) |

รอบนี้ยังไม่มีโค้ดใน data_engine เรียก package นี้ (การต่อ shim `rs_score.py` เป็นขั้น 3 ของสเปก pilot)

## ติดตั้ง
```bash
pip install --no-deps "lekkung-core @ git+https://github.com/lekkung-ai/lekkung-data-engine@core-v0.1.0#subdirectory=packages/core"
# พัฒนาในเครื่อง
pip install -e "packages/core[dev]"
```
ปักด้วย tag `core-v*` เสมอ · `--no-deps` เพราะผู้ใช้ปัก pandas/numpy เอง

## เทสต์
- `pytest packages/core` — unit test (ข้อมูลสังเคราะห์) รันใน CI ทุก PR ที่แตะ `packages/core/` (workflow `core-test`)
- golden test: ข้อมูลจริงอยู่ใน `lekkung-ai/group-rotation` (private) โฟลเดอร์ `tests/core_golden/<วัน>/`
  ```bash
  LEKKUNG_CORE_GOLDEN_DIR=<group-rotation>/tests/core_golden pytest packages/core/tests/test_rs_golden.py
  ```
  ต้องใช้ python minor / pandas / numpy ตาม `meta.json` ของแต่ละวัน (test เช็คให้) และต้องมี `pyarrow`
  เกณฑ์: `RS_Rating` ตรง 100% · `RS_Raw` ต่างได้ ≤ 1e-12 · ไม่ตั้งตัวแปร = skip

## กฎ
- ห้ามมีข้อมูลราคา, path ของเครื่อง, token หรือเกณฑ์ที่ต้องเก็บเป็นความลับ (repo public)
- แก้สูตร = ต้องรัน golden test ก่อน
