import pytest
from app.services.efax.service import send_fax_service
from app.mcp.efax_tools import send_fax

pytestmark = pytest.mark.anyio("asyncio")

class DummyFile:
    def __init__(self):
        self.filename = "dummy.pdf"
        self.content = (
            b"%PDF-1.4\n"
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>\nendobj\n"
            b"xref\n0 4\n"
            b"0000000000 65535 f \n"
            b"0000000010 00000 n \n"
            b"0000000060 00000 n \n"
            b"0000000117 00000 n \n"
            b"trailer\n<< /Size 4 /Root 1 0 R >>\n"
            b"startxref\n178\n"
            b"%%EOF\n"
        )

    async def read(self):
        return self.content

@pytest.mark.anyio("asyncio")
async def test_send_fax_tool(monkeypatch, tmp_path):
    pdf_path = tmp_path / "test.pdf"
    pdf_path.write_bytes(
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>\nendobj\n"
        b"xref\n0 4\n"
        b"0000000000 65535 f \n"
        b"0000000010 00000 n \n"
        b"0000000060 00000 n \n"
        b"0000000117 00000 n \n"
        b"trailer\n<< /Size 4 /Root 1 0 R >>\n"
        b"startxref\n178\n"
        b"%%EOF\n"
    )

    async def fake_send_fax_service(*args, **kwargs):
        return {"status": "queued", "fax_ids": {"to": "12345"}}

    # Patch with async stub
    monkeypatch.setattr("app.mcp.efax_tools.send_fax_service", fake_send_fax_service)

    result = await send_fax(
        to_number="+14722130715",
        from_number="+18723169307",
        cover_letter="Test letter",
        file_path=str(pdf_path)
    )

    assert result["status"] == "queued"
    assert "fax_ids" in result
