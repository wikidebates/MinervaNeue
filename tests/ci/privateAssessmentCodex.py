#!/usr/bin/env python3
"""Exercise private Minerva CSS and Core ResourceLoader on a disposable wiki only."""
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen
from playwright.sync_api import expect, sync_playwright

BASE = 'http://127.0.0.1:8765'
PAGES = ['WDA fixture A', 'WDA fixture B']
ALLOWED = {'action','page','useskin','uselang','format','formatversion',
           'maxlag','requestid','errorformat','errorlang','errorsuselocal','origin'}

def page_url(title):
    return BASE+'/index.php?'+urlencode({'title': title,'useskin':'minerva','uselang':'fr'})

def counts(database):
    with sqlite3.connect(database.as_uri()+'?mode=ro', uri=True) as db:
        return tuple(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0] for table in ('page','revision'))

def wait_server():
    for _ in range(100):
        try:
            with urlopen(page_url('WDA fixture outside'), timeout=2) as res:
                if res.status == 200:
                    return
        except OSError:
            time.sleep(.2)
    raise RuntimeError('Disposable server unavailable')

def luminance(color):
    rgb=[float(v) for v in re.findall(r'[\d.]+',color)]
    assert len(rgb)==3 or (len(rgb)==4 and rgb[3]==1), 'Expected opaque color'
    linear=[v/255/12.92 if v/255<=.04045 else ((v/255+.055)/1.055)**2.4 for v in rgb[:3]]
    return sum(a*b for a,b in zip(linear,[.2126,.7152,.0722]))

def theme(page,name):
    page.evaluate("""pref=>{
        document.documentElement.classList.remove('skin-theme-clientpref-os','skin-theme-clientpref-day','skin-theme-clientpref-night');
        document.documentElement.classList.add('skin-theme-clientpref-'+pref);
    }""",'day' if name=='light' else 'night')

def no_overflow(panel):
    assert panel.locator('#wk-reading-content').evaluate('e=>e.scrollWidth<=e.clientWidth+3'), 'Horizontal overflow'

def check_choices(page,panel,name,width,artifacts):
    theme(page,name)
    no_overflow(panel)
    minimum={}
    for choice,label,border,primary in [('selected','Fondé',3,False),('unselected','Discutable',1,True)]:
        control=panel.get_by_role('button',name=label,exact=True)
        expect(control).to_have_attribute('aria-pressed','false' if primary else 'true')
        assert ('cdx-button--weight-primary' in control.get_attribute('class').split())==primary
        ratios=[]
        for interaction in ['rest','hover','focus']:
            control.evaluate('e=>e.blur()')
            page.mouse.move(0,0)
            if interaction=='hover':
                control.hover()
            elif interaction=='focus':
                control.focus()
                page.keyboard.press('Shift+Tab')
                page.keyboard.press('Tab')
                expect(control).to_be_focused()
            values=control.evaluate("""e=>{
                const s=getComputedStyle(e);
                return {color:s.color,bg:s.backgroundColor,border:parseFloat(s.borderTopWidth),
                    height:e.getBoundingClientRect().height,focus:e.matches(':focus-visible'),
                    outline:parseFloat(s.outlineWidth),shadow:s.boxShadow};
            }""")
            a,b=luminance(values['color']),luminance(values['bg'])
            ratio=(max(a,b)+.05)/(min(a,b)+.05)
            assert ratio>=4.5 and values['border']==border and values['height']>=44, (width,name,choice,interaction,values,ratio)
            if interaction=='focus':
                assert values['focus'] and (values['outline']>=2 or values['shadow']!='none')
            if interaction=='rest':
                native=control.evaluate("""(e,primary)=>{
                    const ref=document.createElement('button');
                    ref.type='button';
                    ref.className='cdx-button cdx-button--size-large cdx-button--action-progressive'+(primary?' cdx-button--weight-primary':'');
                    ref.style.cssText='position:absolute;visibility:hidden;pointer-events:none';
                    ref.textContent='Fixture';
                    e.closest('fieldset').append(ref);
                    const s=getComputedStyle(ref),result={color:s.color,bg:s.backgroundColor,minHeight:parseFloat(s.minHeight),border:parseFloat(s.borderTopWidth)};
                    ref.remove();return result;
                }""",primary)
                assert native['color']==values['color'] and native['bg']==values['bg']
                assert native['minHeight']>=44 and native['border']==1
            ratios.append(ratio)
        minimum[choice]=round(min(ratios),2)
    print('Exact private Minerva contrast '+json.dumps({'width':width,'theme':name,**minimum}),flush=True)
    panel.get_by_role('button',name='Fondé',exact=True).scroll_into_view_if_needed()
    page.screenshot(path=str(artifacts/f'{width}-choices-{name}.png'),animations='disabled')

def journey(browser,width,artifacts):
    context=browser.new_context(viewport={'width':width,'height':900},is_mobile=True,has_touch=True,
        user_agent='Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 Chrome/130.0.0.0 Mobile Safari/537.36',
        locale='fr-FR',service_workers='block',accept_downloads=True)
    # This focused fixture is not a cache performance test.
    context.route('**/*',lambda route:route.continue_() if urlsplit(route.request.url).netloc=='127.0.0.1:8765' and urlsplit(route.request.url).scheme=='http' else route.abort())
    page=context.new_page()
    page.set_default_timeout(30000)
    requests,writes,errors=[],[],[]
    def audit(req):
        parsed=urlsplit(req.url)
        if parsed.netloc!='127.0.0.1:8765':
            return
        if req.method!='GET' and parsed.path in ['/api.php','/index.php']:
            writes.append(req.method)
        params=parse_qs(parsed.query)
        if params.get('action')==['wikidebatesreading']:
            requests.append((req.method,params))
    page.on('request',audit)
    page.on('pageerror',lambda e:errors.append(type(e).__name__))
    try:
        page.goto(page_url('WDA fixture outside'),wait_until='domcontentloaded')
        page.wait_for_function('window.mw && mw.loader && mw.config')
        assert page.evaluate("mw.config.get('skin')==='minerva'")
        assert page.evaluate("mw.config.get('wgWikidebatesDebateAssessment')!==true")
        expect(page.locator('.wde-debate-launch')).to_have_count(0)
        page.goto(page_url('WDA fixture debate'),wait_until='domcontentloaded')
        page.wait_for_function("window.mw && mw.loader.getState('ext.wikidebates.assessment.launch')==='ready'")
        assert page.evaluate("mw.loader.getState('ext.wikidebates.assessment.button.styles')==='ready'")
        toggle=page.locator('.wde-debate-launch > button')
        expect(toggle).to_have_count(1)
        if not toggle.is_visible():
            page.locator('h2.wk-icon-selfeval').click()
        expect(toggle).to_be_visible()
        assert not requests
        toggle.click()
        panel=page.locator('#wk-reading-mode[data-wk-reading-activity]')
        expect(panel).to_be_visible()
        founded=panel.get_by_role('button',name='Fondé',exact=True)
        expect(founded).to_be_enabled()
        expect(panel.locator('.wk-assessment-argument-title')).to_have_text('Argument fictif A')
        expect(panel.locator('.wk-assessment-banner.bandeau-en-tete.wk-icon-selfeval')).to_have_count(1)
        expect(panel.locator('.wk-assessment-advice.boite-info strong').first).to_be_attached()
        expect(panel.locator('.wk-assessment-choice.cdx-button.cdx-button--size-large')).to_have_count(9)
        founded.click()
        for name in ['light','dark']:
            check_choices(page,panel,name,width,artifacts)
        panel.get_by_role('button',name='Très important',exact=True).click()
        expect(panel.locator('.wk-assessment-argument-title')).to_have_text('Argument fictif B')
        debatable=panel.get_by_role('button',name='Discutable',exact=True)
        expect(debatable).to_be_enabled()
        debatable.click()
        panel.get_by_role('button',name='Important',exact=True).click()
        expect(panel.locator('.wk-assessment-result--pro')).to_have_text('Pour : 12 points (75 %)')
        expect(panel.locator('.wk-assessment-result--con')).to_have_text('Contre : 4 points (25 %)')
        expect(panel.locator('.wk-assessment-point-mark.is-pro')).to_have_count(12)
        expect(panel.locator('.wk-assessment-point-mark.is-con')).to_have_count(4)
        for name in ['light','dark']:
            theme(page,name)
            no_overflow(panel)
            panel.locator('.wk-assessment-share').scroll_into_view_if_needed()
            page.screenshot(path=str(artifacts/f'{width}-summary-{name}.png'),animations='disabled')
            panel.locator('.wk-assessment-detail-list').first.scroll_into_view_if_needed()
            page.screenshot(path=str(artifacts/f'{width}-details-{name}.png'),animations='disabled')
        assert len(requests)==2, 'Expected exactly two argument reads'
        assert [p['page'][0].replace('_',' ') for _,p in requests]==PAGES
        assert all(method=='GET' and set(params)<=ALLOWED for method,params in requests)
        assert not writes and not errors
        print(f'Exact private Minerva {width}px: native choices, private HTTP, summary PASS',flush=True)
    finally:
        context.close()

if __name__=='__main__':
    if os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('GITHUB_REPOSITORY')!='wikidebates/MinervaNeue':
        raise SystemExit('Private disposable CI only')
    database,artifacts=map(lambda p:Path(p).resolve(strict=True),sys.argv[1:])
    assert database.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve())
    assert artifacts.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve())
    wait_server()
    before=counts(database)
    with sync_playwright() as p:
        exe=shutil.which('chromium') or shutil.which('google-chrome') or shutil.which('chromium-browser')
        browser=p.chromium.launch(executable_path=exe,args=['--no-sandbox','--disable-background-networking','--disable-quic','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','--force-webrtc-ip-handling-policy=disable_non_proxied_udp'])
        try:
            for width in [390,320]:
                journey(browser,width,artifacts)
        finally:
            browser.close()
    assert counts(database)==before, 'Unexpected page or revision mutation'
    print('Exact private Minerva assessment CSS acceptance PASS; site CSS not loaded',flush=True)
