"""Navigate the weekly home using the visible disclosure controls in Chrome."""

from defusedxml import ElementTree
from playwright.sync_api import expect


def calendar(panel, title=None):
    section = panel.locator(".weekly-calendar")
    if title:
        section = section.filter(has_text=title)
    if section.get_attribute("open") is None:
        section.locator(":scope > summary").click()
    expect(section.locator(".weekly-series")).to_be_visible()


def more_plans(panel):
    expect(panel.locator(".weekly-starts")).to_be_attached()
    section = panel.locator(".weekly-other")
    if section.count() and section.get_attribute("open") is None:
        section.locator(":scope > summary").click()
    expect(panel.locator(".weekly-starts")).to_be_visible()


def rendered_text(pages):
    return "".join(node.text or "" for page in pages
                   for node in ElementTree.fromstring(page, forbid_dtd=True).findall(".//{*}text"))
