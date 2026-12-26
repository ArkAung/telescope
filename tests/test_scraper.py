"""Unit tests for generic web-feed HTML parsing and caption linking."""

from __future__ import annotations

from app.scraper import ScrapedPost, link_context_captions, parse_feed_html

SAMPLE_HTML = """
<!doctype html>
<html>
<head>
  <link rel="prev" href="/feed/testfeed?before=100">
</head>
<body>
  <div class="widget_message_wrap">
    <div class="widget_message" data-post="testfeed/101">
      <div class="widget_message_user">
        <i class="widget_message_user_photo">
          <img src="https://cdn.example.com/avatar-should-be-ignored.jpg" />
        </i>
      </div>
      <div class="widget_message_text">Announcement caption for published list</div>
      <div class="widget_message_footer">
        <a class="widget_message_date" href="https://example.com/posts/101">
          <time datetime="2026-12-24T10:00:00+00:00"></time>
        </a>
      </div>
    </div>
  </div>

  <div class="widget_message_wrap">
    <div class="widget_message" data-post="testfeed/102">
      <div class="widget_message_user">
        <i class="widget_message_user_photo">
          <img src="https://cdn.example.com/avatar-should-be-ignored.jpg" />
        </i>
      </div>
      <a class="widget_message_photo_wrap" href="https://example.com/posts/102?single" style="background-image:url('https://cdn.example.com/page1.jpg')"></a>
      <a class="widget_message_photo_wrap" href="https://example.com/posts/104?single" style="background-image:url('https://cdn.example.com/page2.jpg')"></a>
      <a class="widget_message_photo_wrap" href="https://example.com/posts/102?single" style="background-image:url('https://cdn.example.com/page1.jpg')"></a>
      <div class="widget_message_footer">
        <a class="widget_message_date" href="https://example.com/posts/102">
          <time datetime="2026-12-24T10:00:10+00:00"></time>
        </a>
      </div>
    </div>
  </div>

  <div class="widget_message_wrap">
    <div class="widget_message" data-post="testfeed/103">
      <div class="widget_message_document_title">scan_0001.jpg</div>
      <div class="widget_message_footer">
        <a class="widget_message_date" href="https://example.com/posts/103">
          <time datetime="2026-12-24T12:00:00+00:00"></time>
        </a>
      </div>
    </div>
  </div>
</body>
</html>
"""


def test_parse_feed_html_extracts_photos_docs_and_prev_link() -> None:
    posts, prev_url = parse_feed_html(SAMPLE_HTML, feed_url="https://example.com/feed/testfeed")
    assert prev_url == "https://example.com/feed/testfeed?before=100"
    assert len(posts) == 3

    p101, p102, p103 = posts
    assert p101.post_id == 101
    assert p101.source_name == "testfeed"
    assert p101.source_url == "https://example.com/posts/101"
    assert p101.caption == "Announcement caption for published list"
    assert p101.photo_urls == []

    # Must ignore avatar <img> and deduplicate repeated photo URLs
    assert p102.post_id == 102
    assert p102.photo_urls == [
        "https://cdn.example.com/page1.jpg",
        "https://cdn.example.com/page2.jpg",
    ]
    assert p102.photo_message_urls == [
        "https://example.com/posts/102?single",
        "https://example.com/posts/104?single",
    ]
    assert p102.source_url == "https://example.com/posts/102"

    assert p103.post_id == 103
    assert p103.photo_urls == []
    assert p103.document_titles == ["scan_0001.jpg"]


def test_link_context_captions_respects_time_window() -> None:
    posts = [
        ScrapedPost(
            post_id=10,
            source_name="f",
            source_url="https://example.com/10",
            posted_at="2026-12-24T10:00:00+00:00",
            caption="List header",
        ),
        ScrapedPost(
            post_id=11,
            source_name="f",
            source_url="https://example.com/11",
            posted_at="2026-12-24T10:02:00+00:00",
            photo_urls=["https://example.com/a.jpg"],
        ),
        ScrapedPost(
            post_id=12,
            source_name="f",
            source_url="https://example.com/12",
            posted_at="2026-12-24T10:20:00+00:00",
            photo_urls=["https://example.com/b.jpg"],
        ),
    ]
    linked = link_context_captions(posts, max_gap_seconds=300)
    assert linked[0].context_caption == "List header"
    assert linked[1].context_caption == "List header"
    assert linked[2].context_caption == ""


async def test_download_image_rejects_non_http_scheme() -> None:
    import pytest

    from app.scraper import download_image

    with pytest.raises(ValueError, match="Unsupported image URL scheme"):
        await download_image("file:///etc/passwd")
    with pytest.raises(ValueError, match="Unsupported image URL scheme"):
        await download_image("ftp://example.com/image.jpg")


def test_find_media_document_titles() -> None:
    from scripts.scan_once import find_media_document_titles

    docs = [
        "scan_0001.jpg",
        "SCAN_0002.JPEG",
        "page3.png",
        "page4.webp",
        "notice.pdf",
        "notes.txt",
        "archive.zip",
    ]
    assert find_media_document_titles(docs) == [
        "scan_0001.jpg",
        "SCAN_0002.JPEG",
        "page3.png",
        "page4.webp",
        "notice.pdf",
    ]


def test_is_excluded_by_caption() -> None:
    from app.scraper import is_excluded_by_caption

    assert is_excluded_by_caption("Unclaimed items list", "", "lost and found, unclaimed") is True
    assert is_excluded_by_caption("", "Context: LOST AND FOUND notice", "lost and found") is True
    assert is_excluded_by_caption("Approved schedule", "", "lost and found, unclaimed") is False
    assert is_excluded_by_caption("Anything", "", "") is False
    assert is_excluded_by_caption("Anything", "", " ,  , ") is False


