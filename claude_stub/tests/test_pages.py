import httpx
import pytest
from httpx import ASGITransport

from claude_stub import console, pages


@pytest.fixture
async def client():
    async with httpx.AsyncClient(
        transport=ASGITransport(app=console.app), base_url="http://console.test"
    ) as client:
        yield client


async def test_readme_page_renders_the_readme_file(client):
    response = await client.get("/readme")

    assert response.status_code == 200
    assert "<h1>claude-stub</h1>" in response.text
    assert "<table>" in response.text
    assert 'href="/qa"' in response.text


async def test_qa_page_renders_the_qa_file(client):
    response = await client.get("/qa")

    assert response.status_code == 200
    assert "<h1>常见问题</h1>" in response.text
    assert "为什么同一个域名不会每次都出现" in response.text
    assert 'href="/readme"' in response.text


async def test_ledger_page_links_to_both_document_pages(client):
    response = await client.get("/")

    assert response.status_code == 200
    assert 'href="/readme"' in response.text
    assert 'href="/qa"' in response.text


async def test_document_pages_use_the_ledger_page_stylesheet(client):
    response = await client.get("/qa")

    assert response.text.count("<style>") == 1
    assert "--paper:" in response.text
    assert ".doc-body table" in response.text


def test_markdown_tables_are_rendered_and_raw_html_is_escaped():
    html = pages.render_markdown("| 列一 | 列二 |\n|---|---|\n| 1 | 2 |\n\n<script>alert(1)</script>")

    assert "<table>" in html
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
