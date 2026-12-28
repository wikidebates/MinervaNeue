#!/usr/bin/env python3
"""Real anonymous/mobile and authenticated PageForms + VEForAll smoke.

The only permitted host is the loopback MediaWiki/SQLite wiki started by
privateFarmIntegration.sh inside the disposable private GitHub Actions runner.
"""
import json
import os
import sys
import time
from urllib.parse import quote, urlsplit

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

BASE = "http://127.0.0.1:8765"
MODE = os.environ["MINERVA_CI_MODE"]
USER = "Admin"
PASSWORD = "Disposable-MediaWiki-Test-2026"


def require(condition, message):
	if not condition:
		raise AssertionError(message)


def local_request(route):
	url = urlsplit(route.request.url)
	if url.scheme in ("http", "https") and url.hostname not in ("127.0.0.1", "localhost"):
		raise AssertionError("Unexpected non-loopback HTTP request in disposable browser test")
	route.continue_()


def api_json(response):
	require(response.status == 200, "MediaWiki API returned HTTP " + str(response.status))
	result = response.json()
	require("error" not in result, "MediaWiki API error: " + json.dumps(result.get("error")))
	return result


def login(context):
	response = context.request.get(BASE + "/api.php", params={
		"action": "query", "meta": "tokens", "type": "login", "format": "json"
	})
	token = api_json(response)["query"]["tokens"]["logintoken"]
	response = context.request.post(BASE + "/api.php", form={
		"action": "login", "lgname": USER, "lgpassword": PASSWORD,
		"lgtoken": token, "format": "json"
	})
	result = api_json(response)["login"]
	require(result["result"] == "Success", "Disposable wiki login failed: " + json.dumps(result))


def current_content(context, title):
	response = context.request.get(BASE + "/api.php", params={
		"action": "query", "prop": "revisions", "rvprop": "content",
		"rvslots": "main", "titles": title, "format": "json", "formatversion": "2"
	})
	result = api_json(response)["query"]["pages"][0]
	if "missing" in result or not result.get("revisions"):
		return None
	return result["revisions"][0]["slots"]["main"]["content"]


def check_footer_home(page, context):
	"""Use the content-language main page and the native local URL, then tap."""
	result = api_json(context.request.get(BASE + "/api.php", params={
		"action": "query", "meta": "siteinfo", "siprop": "general",
		"format": "json"
	}))["query"]["general"]
	home = result["mainpage"]
	require(":" in home and home.endswith("CI Accueil"),
		"Expected the disposable configured namespaced home page: " + home)
	header = page.locator(".branding-box > a")
	footer = page.locator(".minerva-footer-logo > a")
	require(header.count() == 1 and footer.count() == 1,
		"Both Minerva home links are present")
	require(footer.get_attribute("href") == header.get_attribute("href"),
		"Footer must reuse the native header main-page URL")
	require(page.evaluate("() => mw.config.get('wgPageName')") != home.replace(" ", "_"),
		"Navigation starts away from the configured home page")
	footer.tap(timeout=10000)
	page.wait_for_function(
		"home => window.mw && mw.config.get('wgPageName') === home",
		arg=home.replace(" ", "_"), timeout=20000)
	print("PASS footer logo navigates to configured main page " + home, flush=True)


def check_main_menu_transition(page):
	"""Actual native drawer, compiled CSS and ordinary open/close taps."""
	page.wait_for_function(
		"() => document.body.classList.contains('minerva-animations-ready')",
		timeout=20000)
	durations = page.evaluate("""() => {
		const style = getComputedStyle(document.getElementById('mw-mf-page-left'));
		const properties = style.transitionProperty.split(',').map(p => p.trim());
		const times = style.transitionDuration.split(',').map(d => d.trim());
		return Object.fromEntries(properties.map((property, i) => {
			const value = times[i % times.length];
			return [property.replace(/^-webkit-/, ''),
				parseFloat(value) * (value.endsWith('ms') ? 1 : 1000)];
		}));
	}""")
	expected = int(os.environ["MINERVA_CI_EXPECTED_MENU_MS"])
	require((MODE == "candidate" and expected == 100) or
		(MODE == "pinned" and expected in (100, 250)),
		"Unexpected declared transition contract for " + MODE)
	require(all(abs(durations.get(prop, -1) - expected) < 0.1
		for prop in ("opacity", "visibility", "transform")),
		"Unexpected computed menu transitions: " + json.dumps(durations))
	original_url = page.url
	page.locator("#mw-mf-main-menu-button").tap(timeout=10000)
	page.wait_for_function("""() => {
		const menu = document.getElementById('mw-mf-page-left');
		const input = document.getElementById('main-menu-input');
		const rect = menu.getBoundingClientRect();
		return input.checked && getComputedStyle(menu).visibility === 'visible' &&
			rect.left >= -1 && rect.right > 0;
	}""", timeout=10000)
	# The drawer is at most 80% wide; dismiss with the real exposed mask,
	# not a forced click or direct change to the checkbox.
	mask = page.locator(".main-menu-mask")
	box = mask.bounding_box(timeout=10000)
	require(box is not None and box["width"] > 20, "Main menu mask not available")
	mask.tap(position={"x": box["width"] - 10, "y": box["height"] / 2}, timeout=10000)
	page.wait_for_function("""() => {
		const menu = document.getElementById('mw-mf-page-left');
		return !document.getElementById('main-menu-input').checked &&
			getComputedStyle(menu).visibility === 'hidden' &&
			menu.getBoundingClientRect().right <= 1;
	}""", timeout=10000)
	require(page.url == original_url, "Main menu unexpectedly navigated")
	print("PASS native drawer open/close and computed CSS " + json.dumps(durations),
		flush=True)


def check_section_heading_geometry(page):
	"""Keep the server-rendered native H2 stable when MobileFrontend initializes."""
	result = page.evaluate("""() => {
		const root = document.documentElement;
		const originalClass = root.className;
		const parent = document.querySelector('#content .content .mw-parser-output') ||
			document.querySelector('#content .mw-parser-output');
		if (!parent) throw new Error('Missing Minerva content fixture host');
		const style = document.createElement('style');
		// The production site supplies these low-specificity presentation rules
		// in site.styles; the disposable wiki does not have those wiki pages.
		style.textContent = `
			:where(.wd-h2-geometry).wk-icon-before {
				position: relative; --wd-icon-left: 0px; --wd-icon-size: 17px;
			}
			:where(.wd-h2-geometry).wk-icon-before::before {
				content: ""; position: absolute; left: var(--wd-icon-left);
				width: 17px; height: 21px;
			}
			:where(.wd-h2-geometry) .bouton-modifier {
				white-space: nowrap; padding-left: 4px;
			}
			:where(.wd-h2-geometry) .bouton-modifier a {
				display: inline-block; font-size: 0;
			}
		`;
		document.head.append(style);
		const heading = document.createElement('h2');
		heading.className = 'wd-h2-geometry section-heading wk-icon-before wk-native-editable-section';
		heading.setAttribute('onclick', 'mfTempOpenSection(1)');
		heading.innerHTML = '<span class="indicator mf-icon mf-icon-expand mf-icon--small"></span>' +
			'<span class="mw-headline">A long section heading that wraps on a narrow phone</span>' +
			'<span class="bouton-modifier wk-native-section-editor"><a href="#geometry">&nbsp;</a></span>';
		parent.append(heading);
		const headline = heading.querySelector('.mw-headline');
		const editor = heading.querySelector('.wk-native-section-editor');
		const rect = node => {
			const box = node.getBoundingClientRect();
			return [box.x, box.y, box.width, box.height];
		};
		const capture = () => ({
			heading: rect(heading), title: rect(headline), editor: rect(editor),
			iconLeft: getComputedStyle(heading, '::before').left,
			fontSize: getComputedStyle(heading).fontSize,
			lineHeight: getComputedStyle(heading).lineHeight,
			link: getComputedStyle(editor.firstElementChild).display
		});
		const reset = () => {
			heading.classList.remove('collapsible-heading', 'open-block');
			heading.setAttribute('onclick', 'mfTempOpenSection(1)');
		};
		const initialize = open => {
			heading.removeAttribute('onclick');
			heading.classList.add('collapsible-heading');
			heading.classList.toggle('open-block', open);
		};
		try {
			const samples = {};
			for (const open of [false, true]) {
				root.classList.remove('client-nojs', 'mf-expand-sections-clientpref-0',
					'mf-expand-sections-clientpref-1');
				root.classList.add('client-js', 'mf-expand-sections-clientpref-' + Number(open));
				reset();
				const before = capture();
				initialize(open);
				samples[open ? 'expanded' : 'collapsed'] = {before, after: capture()};
			}
			reset();
			root.classList.remove('client-js');
			root.classList.add('client-nojs');
			samples.nojs = capture();
			return samples;
		} finally {
			root.className = originalClass;
			heading.remove();
			style.remove();
		}
	}""")
	for mode in ("collapsed", "expanded"):
		before, after = result[mode]["before"], result[mode]["after"]
		require(before["iconLeft"] == after["iconLeft"] == "24px",
			"Section icon moved during " + mode + " initialization: " + json.dumps(result))
		require(before["fontSize"] == after["fontSize"] and before["lineHeight"] == after["lineHeight"],
			"Section typography changed during initialization: " + json.dumps(result))
		for element in ("heading", "title", "editor"):
			require(all(abs(a - b) <= 1 for a, b in zip(before[element], after[element])),
				"Section " + element + " shifted during " + mode + " initialization: " + json.dumps(result))
		expected = "none" if mode == "collapsed" else "inline-block"
		require(before["link"] == after["link"] == expected,
			"Section edit control changed visibility: " + json.dumps(result))
	require(result["nojs"]["link"] != "none" and result["nojs"]["iconLeft"] == "0px",
		"No-JS section should retain its edit link and unshifted icon: " + json.dumps(result))
	print("PASS native H2 geometry before/after mobile initialization", flush=True)


def check_closed_section_spacing(page):
	"""Measure cumulative H2 positions across the real legacy section states."""
	result = page.evaluate("""() => {
		const root = document.documentElement;
		const originalClass = root.className;
		const parent = document.querySelector('#content .content .mw-parser-output') ||
			document.querySelector('#content .mw-parser-output');
		if (!parent) throw new Error('Missing Minerva content fixture host');
		const headings = [], blocks = [];
		const names = ['Résumé', 'Citations', 'Références', 'Justifications', 'Objections', 'Débat parent'];
		for (const name of names) {
			const heading = document.createElement('h2');
			heading.className = 'section-heading';
			heading.setAttribute('onclick', 'mfTempOpenSection(1)');
			heading.innerHTML = '<span class="indicator mf-icon mf-icon-expand mf-icon--small"></span>' +
				'<span class="mw-headline"></span>';
			heading.lastElementChild.textContent = name;
			const block = document.createElement('section');
			block.className = 'mf-section-1 collapsible-block';
			block.innerHTML = '<p>Section contents must not be visible before initialization.</p>' +
				'<p>Another paragraph that would otherwise move all following sections.</p>';
			parent.append(heading, block);
			headings.push(heading);
			blocks.push(block);
		}
		const capture = () => ({
			positions: headings.map(h => h.getBoundingClientRect().top - headings[0].getBoundingClientRect().top),
			heights: blocks.map(b => b.getBoundingClientRect().height),
			display: getComputedStyle(blocks[0]).display,
			visibility: getComputedStyle(blocks[0]).contentVisibility
		});
		const reset = () => {
			headings.forEach(h => {
				h.classList.remove('collapsible-heading', 'open-block');
				h.setAttribute('onclick', 'mfTempOpenSection(1)');
			});
			blocks.forEach(b => {
				b.classList.remove('collapsible-block-js', 'open-block');
				b.removeAttribute('hidden');
			});
		};
		const initialize = () => {
			headings.forEach(h => {
				h.removeAttribute('onclick');
				h.classList.add('collapsible-heading');
			});
			blocks.forEach(b => {
				b.classList.add('collapsible-block-js');
				b.setAttribute('hidden', 'until-found');
			});
		};
		try {
			root.classList.remove('client-nojs', 'mf-expand-sections-clientpref-1');
			root.classList.add('client-js', 'mf-expand-sections-clientpref-0');
			const before = capture();
			// Reproduce MobileFrontend's original initial display:none
			// independently of the candidate override, for comparison.
			blocks.forEach(b => b.style.setProperty('display', 'none', 'important'));
			const oldBefore = capture();
			blocks.forEach(b => b.style.removeProperty('display'));
			initialize();
			const after = capture();
			blocks[0].removeAttribute('hidden');
			blocks[0].classList.add('open-block');
			headings[0].classList.add('open-block');
			const opened = capture();
			reset();
			root.classList.replace('mf-expand-sections-clientpref-0', 'mf-expand-sections-clientpref-1');
			const expanded = capture();
			root.classList.replace('client-js', 'client-nojs');
			const nojs = capture();
			return {before, oldBefore, after, opened, expanded, nojs,
				supports: CSS.supports('content-visibility', 'hidden'), width: innerWidth};
		} finally {
			root.className = originalClass;
			headings.forEach(h => h.remove());
			blocks.forEach(b => b.remove());
		}
	}""")
	print("CLOSED SECTION SPACING " + json.dumps(result), flush=True)
	require(all(abs(a - b) <= 1 for a, b in zip(
		result["before"]["positions"], result["after"]["positions"])),
		"Collapsed headings shifted vertically during initialization: " + json.dumps(result))
	require(all(h <= 1 for mode in ("before", "after") for h in result[mode]["heights"]),
		"A closed section occupies content height: " + json.dumps(result))
	require(result["opened"]["heights"][0] > 1 and
		result["opened"]["positions"][1] > result["after"]["positions"][1],
		"Opened section did not reveal its content: " + json.dumps(result))
	require(all(h > 1 for mode in ("expanded", "nojs") for h in result[mode]["heights"]),
		"Expanded preference or no-JS content is hidden: " + json.dumps(result))


def run_device(browser_type, device, engine):
	browser = browser_type.launch(headless=True)
	context = browser.new_context(**device)
	context.route("**/*", local_request)
	page = context.new_page()
	errors = []
	console_errors = []
	failed_requests = []
	page.on("pageerror", lambda error: errors.append(str(error)))
	page.on("console", lambda message: console_errors.append(message.text[:900])
		if message.type in ("warning", "error") else None)
	page.on("requestfailed", lambda request: failed_requests.append(request.url))

	try:
		print('STAGE ' + MODE + ' ' + engine + ' anonymous-page', flush=True)
		# Real anonymous Minerva page served by MediaWiki and ResourceLoader.
		response = page.goto(BASE + "/index.php?title=Main_Page&useskin=minerva",
			wait_until="domcontentloaded", timeout=45000)
		require(response is not None and response.status == 200, "Anonymous page did not return 200")
		page.locator("body.skin-minerva").wait_for(state="attached", timeout=20000)
		page.wait_for_function(
			"() => window.mw && mw.config && mw.config.get('skin') === 'minerva'",
			timeout=25000
		)

		check_main_menu_transition(page)
		if MODE == "candidate":
			check_section_heading_geometry(page)
			check_closed_section_spacing(page)
		# The old pinned skin may still contain the regression; require the
		# corrected behavior from the candidate, not the historical baseline.
		if MODE == "candidate":
			check_footer_home(page, context)
		print('STAGE ' + MODE + ' ' + engine + ' api-login', flush=True)
		login(context)
		target = "CI mobile " + MODE + " " + engine
		marker = "CI_BROWSER_" + MODE.upper() + "_" + engine.upper()
		# Lowercase avoids synthetic Shift-modifier differences across engines,
		# while identical letters still detect lost input in the VE model.
		rich_value = "xx"
		url = BASE + "/index.php?title=" + quote(
			"Special:FormEdit/CI Mobile/" + target, safe=":/"
		) + "&useskin=minerva"
		print('STAGE ' + MODE + ' ' + engine + ' form-load', flush=True)
		response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
		require(response is not None and response.status == 200,
			"Special:FormEdit returned HTTP " + str(response.status if response else "none"))
		page.locator("body.skin-minerva").wait_for(state="attached", timeout=20000)
		page.locator("#pfForm").wait_for(state="visible", timeout=25000)
		rich_fields = page.locator("#pfForm textarea.visualeditor")
		rich_field = rich_fields.first
		rich_field.wait_for(state="attached", timeout=15000)
		require(rich_fields.count() == 2,
			"Expected two independent PageForms rich text fields")

		plain = page.locator("#pfForm textarea[name*='Name']").first
		fields = page.locator("#pfForm").evaluate("""form =>
			Array.from(form.querySelectorAll('input, textarea')).map(
				x => ({name: x.name, type: x.type, id: x.id, cls: x.className})
			)""")
		require(plain.count() == 1,
			"PageForms plain input is missing; rendered fields=" + json.dumps(fields))
		plain.fill(marker)
		print('STAGE ' + MODE + ' ' + engine + ' rich-editor-init', flush=True)
		# VEForAll intentionally lazy-loads offscreen PageForms fields. A real
		# user scrolls/taps the textarea before the toolbar is initialized.
		rich_field.scroll_into_view_if_needed(timeout=15000)
		rich_field.tap(timeout=15000)

		# The real VEForAll module must initialize, not just be registered.
		try:
			page.wait_for_function("""() => {
				if (!window.jQuery) return false;
				const field = jQuery('#pfForm textarea.visualeditor').first();
				return field.length === 1 && !!field.data('veForAllTarget') &&
					!!document.querySelector('#pfForm .ve-area-wrapper .ve-ui-toolbar');
			}""", timeout=15000)
		except PlaywrightTimeoutError:
			state = page.evaluate("""() => {
				const names = [
					'ext.veforall.main', 'ext.veforall.core', 'ext.veforall.core.mobile',
					'ext.visualEditor.core', 'ext.visualEditor.core.mobile',
					'ext.pageforms.main'
				];
				const field = window.jQuery && jQuery('#pfForm textarea.visualeditor').first();
				return {
					modules: Object.fromEntries(names.map(name => [name,
						window.mw && mw.loader ? mw.loader.getState(name) : 'no-loader'])),
					hasVe: typeof window.ve !== 'undefined',
					platform: !!(window.ve && ve.init && ve.init.mw && ve.init.mw.Platform),
					visualEditorConfig: !!(window.mw && mw.config.get('wgVisualEditorConfig')),
					lazy: window.mw && mw.config.get('wgVEForAllLazyPageForms'),
					textareaCount: field && field.length,
					pending: !!(field && field.data('veForAllPendingPromise')),
					initializing: !!(field && field.data('veForAllInitializing')),
					target: !!(field && field.data('veForAllTarget')),
					toolbarCount: document.querySelectorAll('#pfForm .ve-ui-toolbar').length,
					marks: performance.getEntriesByType('mark').map(x => x.name)
				};
			}""")
			failed_modules = page.evaluate("""async () => {
				try {
					await mw.loader.using(['ext.veforall.core.mobile']);
					return 'unexpectedly-ready';
				} catch (e) {
					return String(e && e.stack || e).slice(0, 2400);
				}
			}""")
			state["loaderError"] = failed_modules
			state["consoleErrors"] = console_errors[-20:]
			state["failedRequests"] = failed_requests[-20:]
			print("RICH EDITOR DIAGNOSTIC " + json.dumps(state), flush=True)
			raise
		toolbar = page.locator("#pfForm .ve-area-wrapper .ve-ui-toolbar").first
		# VEForAll hides toolbars when a different instance receives focus.
		# With two lazy editors, explicitly touch this editor like a user
		# before testing whether its toolbar becomes visible.
		first_document = page.locator(
			"#pfForm .ve-ce-documentNode[contenteditable='true']").first
		first_document.wait_for(state="visible", timeout=15000)
		first_document.tap()
		toolbar.wait_for(state="visible", timeout=7000)
		group = page.locator(
			"#pfForm .ve-area-wrapper .ve-ui-toolbar > .oo-ui-toolbar-bar "
			"> .oo-ui-toolbar-tools:not(.oo-ui-toolbar-after)"
		).first
		require(group.count() == 1, "Mobile toolbar tools scrollport was not rendered")
		layout = group.evaluate("""el => ({
			overflow: getComputedStyle(el).overflowX,
			viewport: window.innerWidth,
			right: el.getBoundingClientRect().right
		})""")
		require(layout["overflow"] == "auto",
			"VEForAll mobile toolbar is not horizontally scrollable: " + json.dumps(layout))
		require(layout["right"] <= layout["viewport"] + 5,
			"VEForAll mobile toolbar overflows viewport: " + json.dumps(layout))

		# Touch the visual editor, using an actual mobile browser engine.
		document = page.locator("#pfForm .ve-ce-documentNode[contenteditable='true']").first
		document.wait_for(state="visible", timeout=30000)
		print('STAGE ' + MODE + ' ' + engine + ' rich-editor-tap', flush=True)
		document.tap()
		# Mobile keyboards begin typing only once VE's surface/caret have focus.
		# Synthetic Playwright keys otherwise precede the selection transition.
		page.wait_for_function("""() => {
			const target = jQuery('#pfForm textarea.visualeditor').first().data('veForAllTarget');
			const surface = target && target.getSurface();
			return surface && surface.getModel().getSelection() !== null;
		}""", timeout=7000)
		page.wait_for_timeout(400)
		# Playwright's synthetic End key is not part of an iPhone keyboard.
		# Avoid moving WebKit's native caret with a non-mobile key.
		if engine != "iphone-webkit":
			document.press("End")
			page.wait_for_timeout(100)
		# Full keydown/keypress/input/keyup events, never direct DOM injection.
		document.press_sequentially(rich_value, delay=100)
		page.wait_for_function("""() => {
			const field = jQuery('#pfForm textarea.visualeditor').first();
			const target = field.data('veForAllTarget');
			return target && target.contentRevision > 0;
		}""", timeout=5000)
		# WebKit may update the underlying VE model before synchronizing the
		# visible contenteditable DOM. Wait briefly, then report both signals.
		try:
			page.wait_for_function("""expected => {
				const node = document.querySelector(
					'#pfForm .ve-ce-documentNode[contenteditable="true"]');
				return node && (node.textContent || '').includes(expected);
			}""", arg=rich_value, timeout=4000)
		except PlaywrightTimeoutError:
			pass
		editor_state = page.evaluate("""() => {
			const field = jQuery('#pfForm textarea.visualeditor').first();
			const target = field.data('veForAllTarget');
			const node = document.querySelector('#pfForm .ve-ce-documentNode[contenteditable="true"]');
			const active = document.activeElement;
			return {
				fieldName: field.attr('name'),
				domText: node ? node.innerText : null,
				domTextContent: node ? node.textContent : null,
				viewHtml: node ? String(node.innerHTML).slice(0, 500) : null,
				activeTag: active ? active.tagName : null,
				activeClass: active ? String(active.className).slice(0, 200) : null,
				pendingSync: field.hasClass('ve-for-all-waiting-for-update'),
				pendingRequest: !!(target && target.pendingUpdatePromise),
				contentRevision: target ? target.contentRevision : null,
				modelHtml: target && target.getSurface() ?
					String(target.getSurface().getHtml()).slice(0, 500) : null,
				textareaValue: String(field.val()).slice(0, 250)
			};
		}""")
		print("RICH INPUT STATE " + json.dumps(editor_state), flush=True)
		require(editor_state["contentRevision"] > 0 and
			rich_value in (editor_state["modelHtml"] or ""),
			"Keyboard input did not update VisualEditor's document model")
		require(rich_value in (editor_state["domText"] or "") or
			rich_value in (editor_state["domTextContent"] or ""),
			"VisualEditor model has input, but the contenteditable DOM did not render it")

		# A second editor must preserve unsaved content from the first.
		print('STAGE ' + MODE + ' ' + engine + ' second-rich-editor', flush=True)
		second_field = rich_fields.last
		second_ready = page.evaluate("""() => {
			return !!jQuery('#pfForm textarea.visualeditor').last().data('veForAllTarget');
		}""")
		if not second_ready:
			second_field.scroll_into_view_if_needed(timeout=15000)
			second_field.tap(timeout=15000)
		page.wait_for_function("""() => {
			const fields = jQuery('#pfForm textarea.visualeditor');
			return fields.length === 2 &&
				!!fields.last().data('veForAllTarget') &&
				document.querySelectorAll('#pfForm .ve-area-wrapper .ve-ui-toolbar').length === 2;
		}""", timeout=20000)
		second_document = page.locator(
			"#pfForm .ve-ce-documentNode[contenteditable='true']").last
		second_document.wait_for(state="visible", timeout=15000)
		second_document.tap()
		page.wait_for_function("""() => {
			const target = jQuery('#pfForm textarea.visualeditor').last().data('veForAllTarget');
			const surface = target && target.getSurface();
			return surface && surface.getModel().getSelection() !== null;
		}""", timeout=7000)
		page.wait_for_timeout(400)
		if engine != "iphone-webkit":
			second_document.press("End")
			page.wait_for_timeout(100)
		second_value = "yy"
		second_document.press_sequentially(second_value, delay=100)
		page.wait_for_function("""() => {
			const target = jQuery('#pfForm textarea.visualeditor').last().data('veForAllTarget');
			return target && target.contentRevision > 0;
		}""", timeout=5000)
		page.wait_for_function("""expected => {
			const nodes = document.querySelectorAll(
				'#pfForm .ve-ce-documentNode[contenteditable="true"]');
			return nodes.length === 2 && (nodes[1].textContent || '').includes(expected);
		}""", arg=second_value, timeout=7000)
		models = page.evaluate("""() => {
			const fields = jQuery('#pfForm textarea.visualeditor');
			const targets = fields.toArray().map(node => jQuery(node).data('veForAllTarget'));
			return {
				independent: targets[0] !== targets[1],
				first: targets[0].getSurface().getHtml(),
				second: targets[1].getSurface().getHtml()
			};
		}""")
		print("TWO RICH EDITORS " + json.dumps(models), flush=True)
		require(models["independent"] and rich_value in models["first"] and
			second_value in models["second"],
			"Two VisualEditor instances do not preserve separate unsaved content")

		# Returning to the first editor must not lose either unsaved model.
		# Use real browser key events (not DOM/model injection) and check the
		# new text separately to avoid relying on WebKit caret placement.
		print('STAGE ' + MODE + ' ' + engine + ' revisit-first-rich-editor', flush=True)
		first_document.tap()
		page.wait_for_function("""() => {
			const target = jQuery('#pfForm textarea.visualeditor').first().data('veForAllTarget');
			const surface = target && target.getSurface();
			return surface && surface.getModel().getSelection() !== null;
		}""", timeout=7000)
		page.wait_for_timeout(400)
		amendment = "zz"
		first_document.press_sequentially(amendment, delay=100)
		page.wait_for_function("""expected => {
			const target = jQuery('#pfForm textarea.visualeditor').first().data('veForAllTarget');
			const html = target && target.getSurface().getHtml();
			const node = document.querySelector(
				'#pfForm .ve-ce-documentNode[contenteditable="true"]');
			return html && html.includes(expected) && node &&
				(node.textContent || '').includes(expected);
		}""", arg=amendment, timeout=7000)
		revisited_models = page.evaluate("""() => {
			return jQuery('#pfForm textarea.visualeditor').toArray().map(node => {
				const target = jQuery(node).data('veForAllTarget');
				return target && target.getSurface().getHtml();
			});
		}""")
		require(len(revisited_models) == 2 and
			all(value in (revisited_models[0] or "")
				for value in (rich_value, amendment)) and
			second_value in (revisited_models[1] or ""),
			"Revisiting first editor lost an unsaved change or changed second editor")

		# Exercise longer, accented input and real paragraph creation.
		# Playwright sends keyboard events to VE; no direct DOM/model writing.
		print('STAGE ' + MODE + ' ' + engine + ' accented-multiline-input', flush=True)
		french_line = "Débat français : idées, économie et solidarité."
		long_line = ("Cette phrase assez longue vérifie que les mots et les espaces " +
			"restent dans le bon ordre sur un écran mobile avec un champ enrichi.")
		first_document.press("Enter")
		first_document.press_sequentially(french_line, delay=35)
		first_document.press("Enter")
		first_document.press_sequentially(long_line, delay=20)
		page.wait_for_function("""expected => {
			const target = jQuery('#pfForm textarea.visualeditor').first().data('veForAllTarget');
			if (!target) return false;
			const html = target.getSurface().getHtml();
			const container = document.createElement('div');
			container.innerHTML = html;
			const text = container.textContent || '';
			return expected.every(item => text.includes(item)) &&
				(container.querySelectorAll('p').length >= 3);
		}""", arg=[french_line, long_line], timeout=15000)

		# Delete an intentional typo with Backspace, verify the final model,
		# then undo a separate short insertion with the real keyboard shortcut.
		print('STAGE ' + MODE + ' ' + engine + ' backspace-and-undo', flush=True)
		typo = "corrigerx"
		corrected = "corriger"
		first_document.press_sequentially(typo, delay=35)
		page.wait_for_function("""expected => {
			const target = jQuery('#pfForm textarea.visualeditor').first().data('veForAllTarget');
			return target && target.getSurface().getHtml().includes(expected);
		}""", arg=typo, timeout=7000)
		first_document.press("Backspace")
		page.wait_for_function("""expected => {
			const target = jQuery('#pfForm textarea.visualeditor').first().data('veForAllTarget');
			if (!target) return false;
			const html = target.getSurface().getHtml();
			return html.includes(expected[0]) && !html.includes(expected[1]);
		}""", arg=[corrected, typo], timeout=7000)

		# Let VE's normal undo coalescing window finish before the next edit.
		page.wait_for_timeout(1600)
		undo_probe = "annulationprovisoire"
		first_document.press_sequentially(undo_probe, delay=45)
		page.wait_for_function("""expected => {
			const target = jQuery('#pfForm textarea.visualeditor').first().data('veForAllTarget');
			return target && target.getSurface().getHtml().includes(expected);
		}""", arg=undo_probe, timeout=7000)
		first_document.press("ControlOrMeta+z")
		page.wait_for_function("""expected => {
			const targets = jQuery('#pfForm textarea.visualeditor').toArray().map(
				node => jQuery(node).data('veForAllTarget'));
			if (!targets[0] || !targets[1]) return false;
			const first = targets[0].getSurface().getHtml();
			const second = targets[1].getSurface().getHtml();
			const container = document.createElement('div');
			container.innerHTML = first;
			const text = container.textContent || '';
			return expected.required.every(item => text.includes(item)) &&
				!text.includes(expected.undone) &&
				second.includes(expected.second);
		}""", arg={
			"required": [rich_value, amendment, french_line, long_line, corrected],
			"undone": undo_probe, "second": second_value
		}, timeout=10000)
		print("KEYBOARD EDITS VERIFIED " + json.dumps({
			"accented": french_line, "multiline": True, "longCharacters": len(long_line),
			"backspace": corrected, "undo": True
		}, ensure_ascii=False), flush=True)

		# Verify responsive toolbar layout at a narrow viewport and after a
		# portrait-to-landscape-sized resize. This does not emulate a physical
		# device rotation or keyboard; it exercises actual browser reflow.
		original_viewport = page.viewport_size
		require(original_viewport is not None and
			original_viewport["width"] < original_viewport["height"],
			"Expected a portrait browser viewport before layout regression")
		viewports = [
			{"width": 320, "height": 640},
			{"width": original_viewport["height"],
				"height": original_viewport["width"]},
			original_viewport
		]
		for size in viewports:
			page.set_viewport_size(size)
			page.wait_for_function(
				"expected => Math.abs(window.innerWidth - expected) <= 3",
				arg=size["width"], timeout=7000
			)
			geometry = page.evaluate("""() => {
				const nodes = Array.from(document.querySelectorAll(
					'#pfForm .ve-area-wrapper .ve-ui-toolbar > .oo-ui-toolbar-bar ' +
					'> .oo-ui-toolbar-tools:not(.oo-ui-toolbar-after)'));
				return {
					viewport: window.innerWidth,
					groups: nodes.map(node => ({
						overflow: getComputedStyle(node).overflowX,
						right: node.getBoundingClientRect().right
					}))
				};
			}""")
			print("MOBILE VIEWPORT " + json.dumps({
				"requested": size, "measured": geometry
			}), flush=True)
			require(len(geometry["groups"]) == 2 and all(
				item["overflow"] == "auto" for item in geometry["groups"]
			), "VEForAll toolbar scrollports disappeared after viewport resize")
			if any(item["right"] > geometry["viewport"] + 5 for item in geometry["groups"]):
				# PageForms itself uses overflow-x:auto for narrow form tables.
				# A toolbar may extend past the viewport but must remain reachable
				# by scrolling that explicit ancestor, without clipping menus.
				reach = page.evaluate("""() => {
					const table = document.querySelector('#pfForm .formtable');
					if (!table) return null;
					const groups = document.querySelectorAll(
						'#pfForm .ve-area-wrapper .ve-ui-toolbar > .oo-ui-toolbar-bar ' +
						'> .oo-ui-toolbar-tools:not(.oo-ui-toolbar-after)');
					const previous = table.scrollLeft;
					const available = table.scrollWidth - table.clientWidth;
					table.scrollLeft = table.scrollWidth;
					const actualScroll = table.scrollLeft;
					const rightAfterScroll = Array.from(groups).map(
						node => node.getBoundingClientRect().right);
					table.scrollLeft = previous;
					return {
						overflow: getComputedStyle(table).overflowX,
						available, actualScroll, rightAfterScroll
					};
				}""")
				print("PAGEFORMS SCROLL REACH " + json.dumps(reach), flush=True)
				require(reach is not None and reach["overflow"] in ("auto", "scroll") and
					reach["available"] > 0 and reach["actualScroll"] > 0 and
					len(reach["rightAfterScroll"]) == 2 and
					all(right <= geometry["viewport"] + 5
						for right in reach["rightAfterScroll"]),
					"Toolbar cannot be reached using the form table's horizontal scroll")
		restored_models = page.evaluate("""() => {
			return jQuery('#pfForm textarea.visualeditor').toArray().map(node => {
				const target = jQuery(node).data('veForAllTarget');
				return target && target.getSurface().getHtml();
			});
		}""")
		require(len(restored_models) == 2 and
			all(value in (restored_models[0] or "")
				for value in (rich_value, amendment, french_line, long_line, corrected)) and
			typo not in (restored_models[0] or "") and
			undo_probe not in (restored_models[0] or "") and
			second_value in (restored_models[1] or ""),
			"Viewport resize discarded or changed edited VEForAll content")

		save = page.locator("#pfForm [name='wpSave']").first
		require(save.count() == 1, "PageForms save action is missing")
		print('STAGE ' + MODE + ' ' + engine + ' form-save', flush=True)
		save.click(timeout=30000)
		content = None
		saved_values = (marker, rich_value, amendment, french_line,
			long_line, corrected, second_value)
		for _ in range(40):
			content = current_content(context, target)
			if (content and all(value in content for value in saved_values) and
				typo not in content and undo_probe not in content):
				break
			time.sleep(0.5)
		require(content is not None and
			all(value in content for value in saved_values) and
			typo not in content and undo_probe not in content,
			"PageForms/VEForAll save did not persist corrected multiline contents; URL=" +
			page.url + " content=" + repr(content)[:700])
		require(not errors, "Browser JavaScript exception(s): " + repr(errors))
		print(json.dumps({
			"mode": MODE,
			"browser": engine,
			"engineVersion": browser.version,
			"checks": [
				"anonymous Minerva HTML", "actual authenticated PageForms",
				"VEForAll initialized", "toolbar visible and scrollable",
				"two independent VEForAll editors", "edit first after second",
				"accented long and multiline keyboard input", "Backspace and keyboard undo",
				"narrow/landscape toolbar reflow",
				"both rich fields saved to disposable SQLite"
			],
			"savedTitle": target, "layout": layout,
			"javascriptErrors": errors
		}, ensure_ascii=False, indent="\t"), flush=True)
	except Exception:
		print("BROWSER FAILURE " + MODE + " " + engine +
			" url=" + page.url + " errors=" + json.dumps(errors), file=sys.stderr)
		print("BODY " + page.locator("body").inner_text(timeout=5000)[:700],
			file=sys.stderr)
		raise
	finally:
		context.close()
		browser.close()


def main():
	require(MODE in ("pinned", "candidate"), "Unknown checkout mode")
	require(os.environ.get("GITHUB_ACTIONS") == "true" and
		os.environ.get("GITHUB_REPOSITORY") == "wikidebates/MinervaNeue",
		"Not running inside the private fork GitHub Actions runner")
	engine = os.environ.get("MINERVA_CI_BROWSER", "chromium")
	require(engine in ("chromium", "webkit"), "Unknown browser engine")
	with sync_playwright() as p:
		if engine == "webkit":
			# Real WebKit rendering engine on Linux with an emulated iPhone
			# device profile. This is not Apple's branded Safari or real iOS.
			run_device(p.webkit, p.devices["iPhone 13"], "iphone-webkit")
		else:
			run_device(p.chromium, p.devices["Pixel 7"], "android-chromium")
			run_device(p.chromium, p.devices["iPhone 13"], "iphone-viewport-chromium")


if __name__ == "__main__":
	main()
