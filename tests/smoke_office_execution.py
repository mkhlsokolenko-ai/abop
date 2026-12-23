"""Opt-in UI check. PYTHONPATH=. python tests/smoke_office_execution.py. No external requests."""
import os
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from server.office_execution import ROOT, project


def run(browser, width):
    context = browser.new_context(viewport={'width': width, 'height': 850})
    context.add_init_script("if(location.hostname==='office.test')localStorage.setItem('abop.token','fixture')")
    errors = []
    data = dict(project(changes={}), checked='2026-12-24T00:00:00Z', source='main')
    cards = [dict(id=k, title=v['title'], horizon='H1', priority='P1', track='Office', deps=[],
                  owner='', status='planned', links=[], notes='', description='', acceptance='')
             for k, v in data['links'].items()]
    state = dict(version=1, items=cards, geo={}, history=[])
    page = context.new_page()
    page.set_default_timeout(4000)
    page.on('pageerror', lambda e: errors.append(str(e)))

    def respond(route):
        req = route.request
        u = urlsplit(req.url)
        if u.hostname == 'office.test':
            if u.path == '/office-map':
                return route.fulfill(path=ROOT.parents[1] / 'server/office_map.html')
            if req.headers.get('authorization') == 'Bearer fixture':
                if u.path == '/api/office-map' and req.method == 'GET':
                    return route.fulfill(json=state)
                if u.path == '/api/office-map/execution' and req.method == 'GET':
                    if u.query == 'diagram=true':
                        return route.fulfill(path=ROOT / 'ABOP_Mindmap.html', content_type='text/plain')
                    return route.fulfill(json=data)
                if u.path == '/api/office-map/plan':
                    sprint = [dict(cards[0], ice=6, tasks=['test'], dispatchable=False)]
                    return route.fulfill(json=dict(version=1, sprints=[sprint], excluded=[]))
        errors.append(req.url)
        route.abort()

    context.route('**/*', respond)
    try:
        page.goto('https://office.test/office-map#execution')
        expect(page.locator('#count')).to_contain_text('89 из 89')
        page.select_option('#workType', 'gaps')
        expect(page.locator('#count')).to_contain_text('43 из 89')
        expect(page.locator('.branch')).to_have_count(11)
        page.click('[data-reset]')
        page.fill('#workQ', 'iam-architect')
        page.click('[data-work="OFF-C02-01"]')
        expect(page.locator('#workBody')).to_contain_text('Критерии приёмки')
        page.click('#workBody [data-work="G02"]')
        expect(page.locator('#workBody')).to_contain_text('OFF-D04-01')
        page.keyboard.press('Escape')
        page.click('[data-tab="Задачи"]')
        page.click('[data-id="A01"]')
        page.click('#sources [data-epic="OFFICE:A01"]')
        expect(page.locator('#list .job')).to_have_count(2)
        expect(page.locator('#list [data-work="G01"]')).to_be_visible()
        page.click('#planner')
        page.click('#epics [data-epic="OFFICE:A01"]')
        expect(page.locator('#draft')).not_to_be_visible()
        data.update(project(changes={'G01': dict(status='ACTIVE', owner='test-owner')}))
        data.update(checked='2026-12-24T00:02:00Z')
        page.click('[data-refresh]')
        expect(page.locator('#list [data-work="G01"]')).to_contain_text('test-owner')
        page.click('[data-tab="Карта связей"]')
        frame = page.frame_locator('#diagram')
        expect(frame.locator('#fresh')).to_contain_text('GitHub')
        expect(frame.locator('#stats')).to_contain_text('0/89')
        frame.locator('[data-lane="E"]').first.click()
        expect(frame.locator('body')).to_contain_text('Согласовать независимые сессии')
        frame.locator('#tabs').get_by_text('Зависимости').click()
        expect(frame.locator('svg [data-k="OFF-D04-04"]')).to_have_count(1)
        page.click('[data-tab="Эпики и работы"]')
        cards[0].update(title='Renamed')
        page.reload()
        expect(page.locator('[data-epic="UNLINKED"]')).to_have_count(1)
        cards[0].update(notes='EXEC:G01\nEXEC:V01')
        page.reload()
        expect(page.locator('.branch[data-epic="OFFICE:A01"]')).to_have_count(1)
        expect(page.locator('[data-epic="UNLINKED"]')).to_have_count(0)
        assert not errors, errors
    finally:
        if errors:
            print(errors)
        context.close()


if __name__ == '__main__':
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH'))
        for width in (1440, 390):
            run(browser, width)
            print('Office OK', width)
        browser.close()
