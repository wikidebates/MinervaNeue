#!/usr/bin/env python3
"""Real anonymous/mobile and authenticated PageForms + VEForAll smoke.

The only permitted host is the loopback MediaWiki/SQLite wiki started by
privateFarmIntegration.sh inside the disposable private GitHub Actions runner.
"""
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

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


def run_bundle_sequence(browser, device, engine, authenticated):
	# A Playwright route disables HTTP caching. Use a separate route-free
	# context on the disposable local wiki; never modify HTTP cache headers.
	context = browser.new_context(**device)
	unexpected = []
	context.on("request", lambda request: unexpected.append(True)
		if urlsplit(request.url).scheme in ("http", "https") and
		urlsplit(request.url).hostname not in ("127.0.0.1", "localhost") else None)
	names = ("jquery", "vue")
	samples = []
	try:
		if authenticated:
			login(context)
		for title in ("CI loader A", "CI loader B"):
			page = context.new_page()
			session = None
			requests = {}
			cached = set()
			def on_request(event):
				url = urlsplit(event["request"]["url"])
				params = parse_qs(url.query)
				modules = params.get("modules", [])
				if url.hostname == "127.0.0.1" and url.path.endswith("/load.php") and (
					len(modules) == 1 and modules[0] in names):
					requests[event["requestId"]] = {
						"name": modules[0], "version": params.get("version", [None])[0],
						"lang": params.get("lang", [None])[0],
						"skin": params.get("skin", [None])[0]
					}
			def on_response(event):
				row = requests.get(event["requestId"])
				if row is not None:
					response = event["response"]
					row["status"] = response["status"]
					row["disk"] = response.get("fromDiskCache", False)
					row["serviceWorker"] = response.get("fromServiceWorker", False)
					row["cacheControl"] = next((str(value).lower() for key, value in
						response["headers"].items() if key.lower() == "cache-control"), "")
			def on_extra(event):
				row = requests.get(event["requestId"])
				if row is not None:
					row["networkStatus"] = event["statusCode"]
			try:
				if engine.endswith("chromium"):
					session = context.new_cdp_session(page)
					session.on("Network.requestWillBeSent", on_request)
					session.on("Network.responseReceived", on_response)
					session.on("Network.responseReceivedExtraInfo", on_extra)
					session.on("Network.requestServedFromCache",
						lambda event: cached.add(event["requestId"]))
					session.send("Network.enable")
				response = page.goto(BASE + "/index.php?title=" + quote(title) +
					"&useskin=minerva", wait_until="domcontentloaded", timeout=45000)
				require(response is not None and response.status == 200, "Loader fixture failed")
				page.wait_for_function("""() => window.mw &&
					mw.loader.getState('mediawiki.base') === 'ready'""", timeout=20000)
				require(page.evaluate("() => !!mw.config.get('wgUserName')") == authenticated,
					"Unexpected disposable user identity")
				require(page.evaluate("() => mw.config.get('skin')") == "minerva",
					"Expected actual Minerva")
				page.evaluate("() => mw.loader.using(['jquery', 'vue', 'mediawiki.util'])")
				versions = page.evaluate("""() => Object.fromEntries(['jquery', 'vue']
					.map(name => [name, mw.loader.moduleRegistry[name].version]))""")
				require(all(versions.get(name) for name in names), "Missing module version")
				page.wait_for_function("""() => {
					const store = mw.loader.store;
					const version = mw.loader.moduleRegistry['mediawiki.util'].version;
					try {
						const data = JSON.parse(localStorage.getItem(store.key));
						return store.queue.length === 0 && data?.vary === store.vary &&
							Object.hasOwn(data.items || {}, 'mediawiki.util@' + version);
					} catch (_) { return false; }
				}""", timeout=15000)
				bundles = {}
				if session is not None:
					for name in names:
						rows = [(key, row) for key, row in requests.items() if row["name"] == name]
						require(len(rows) == 1, name + " did not have one standalone URL")
						key, row = rows[0]
						require(row.get("status") == 200 and row.get("version") and
							not row.get("serviceWorker"), "Invalid public bundle: " + name)
						directives = [part.strip() for part in row.get("cacheControl", "").split(",")]
						require("public" in directives and "private" not in directives and
							"no-store" not in directives, "Unexpected public cache policy: " + name)
						row["source"] = ("revalidated" if row.get("networkStatus") == 304 else
							"cache" if row.get("disk") or key in cached else "network")
						bundles[name] = {key: row.get(key) for key in ("version", "lang", "skin", "source")}
				samples.append({"versions": versions, "bundles": bundles})
			finally:
				if session is not None:
					session.detach()
				page.close()
		require(not unexpected, "Unexpected non-loopback HTTP request")
		require(samples[0]["versions"] == samples[1]["versions"], "Module versions changed across pages")
		if engine.endswith("chromium"):
			for name in names:
				first, second = (sample["bundles"][name] for sample in samples)
				require(first["source"] == "network" and second["source"] in ("cache", "revalidated"),
					"Unexpected HTTP cache source for " + name + ": " + json.dumps(samples))
				require(all(first[key] == second[key] for key in ("version", "lang", "skin")),
					"Unstable public HTTP bundle for " + name)
		print("PASS MINERVA LOADER " + json.dumps({
			"mode": MODE, "engine": engine, "authenticated": authenticated, "samples": samples
		}), flush=True)
		return samples[0]["versions"]
	finally:
		context.close()


def startup_sequence(browser, device, engine, authenticated, language, *, prime=False,
		expected_probe=None, return_samples=False):
	"""Natural two-page mobile startup, no forced load, route or cache purge."""
	context = browser.new_context(**device)
	unexpected = []
	context.on("request", lambda request: unexpected.append(True)
		if urlsplit(request.url).scheme in ("http", "https") and
		urlsplit(request.url).hostname not in ("127.0.0.1", "localhost") else None)
	samples = []
	try:
		if authenticated:
			login(context)
		for title in ("CI loader A", "CI loader B"):
			page = context.new_page()
			session = None
			rows = {}
			cached = set()
			errors = []
			page.on("pageerror", lambda error: errors.append(str(error)))
			def on_request(event):
				url = urlsplit(event["request"]["url"])
				params = parse_qs(url.query)
				if url.hostname != "127.0.0.1" or not url.path.endswith("/load.php"):
					return
				if params.get("only") == ["styles"] or "modules" not in params:
					return
				packed = params["modules"][0]
				names = []
				for group in packed.split("|"):
					first, *rest = group.split(",")
					prefix = first[:first.rfind(".") + 1]
					names.extend([first] + [prefix + suffix for suffix in rest])
				rows[event["requestId"]] = {
					"modules": packed, "mobile": "mobile.startup" in names,
					"version": params.get("version", [None])[0],
					"lang": params.get("lang", [None])[0],
					"skin": params.get("skin", [None])[0]
				}
			def on_response(event):
				row = rows.get(event["requestId"])
				if row is not None:
					response = event["response"]
					row["status"] = response["status"]
					row["disk"] = response.get("fromDiskCache", False)
					row["serviceWorker"] = response.get("fromServiceWorker", False)
					row["cacheControl"] = next((str(value).lower() for key, value in
						response["headers"].items() if key.lower() == "cache-control"), "")
			def on_finished(event):
				if event["requestId"] in rows:
					rows[event["requestId"]]["bytes"] = event["encodedDataLength"]
			def on_extra(event):
				if event["requestId"] in rows:
					rows[event["requestId"]]["networkStatus"] = event["statusCode"]
			try:
				if engine.endswith("chromium"):
					session = context.new_cdp_session(page)
					session.on("Network.requestWillBeSent", on_request)
					session.on("Network.responseReceived", on_response)
					session.on("Network.loadingFinished", on_finished)
					session.on("Network.responseReceivedExtraInfo", on_extra)
					session.on("Network.requestServedFromCache",
						lambda event: cached.add(event["requestId"]))
					session.send("Network.enable")
				response = page.goto(BASE + "/index.php?title=" + quote(title) +
					"&useskin=minerva&uselang=" + language, wait_until="load", timeout=45000)
				require(response is not None and response.status == 200, "Startup fixture failed")
				page.wait_for_function("""() => window.mw &&
					mw.loader.getState('mobile.startup') === 'ready'""", timeout=20000)
				identity = page.evaluate("""() => ({
					user: !!mw.config.get('wgUserName'), skin: mw.config.get('skin'),
					language: mw.config.get('wgUserLanguage'),
					version: mw.loader.moduleRegistry['mobile.startup'].version
				})""")
				require(identity["user"] == authenticated and identity["skin"] == "minerva" and
					identity["language"] == language and identity["version"],
					"Unexpected mobile startup identity: " + json.dumps(identity))
				require(page.evaluate("() => window.__wdMobileStartupVersionProbe || null") == expected_probe,
				"Unexpected executed mobile.startup content")
			# Same natural module-store debounce in each arm.
				page.wait_for_timeout(3500)
				require(not errors, "Mobile startup JS errors: " + repr(errors))
				matching = []
				for key, row in rows.items():
					row["source"] = ("revalidated" if row.get("networkStatus") == 304 else
						"cache" if row.get("disk") or key in cached else "network")
					if row["mobile"]:
						matching.append(row)
				if session is not None:
					require(len(matching) == 1, "Expected one mobile.startup script bundle")
					row = matching[0]
					require(row.get("status") == 200 and row.get("version") and
						not row.get("serviceWorker") and row.get("bytes") is not None,
						"Invalid observed startup response")
					directives = [part.strip() for part in row.get("cacheControl", "").split(",")]
					require("public" in directives and "private" not in directives and
						"no-store" not in directives and "no-cache" not in directives,
						"Unexpected startup cache policy")
					if MODE == "candidate":
						require(row["modules"] == "mobile.startup",
							"Candidate must have standalone public URL")
				samples.append({
					"identity": identity, "startup": matching,
					"totalLoaderRequests": len(rows),
					"totalLoaderEncodedBytes": sum(row.get("bytes", 0) for row in rows.values())
				})
			finally:
				if session is not None:
					session.detach()
				page.close()
		require(not unexpected, "Unexpected non-loopback HTTP request")
		print("WD_MOBILE_STARTUP " + json.dumps({
			"mode": MODE, "engine": engine, "language": language,
			"authenticated": authenticated, "prime": prime, "samples": samples
		}), flush=True)
		if prime:
			# A fresh server database learns indirect CSS file dependencies
			# during normal module builds. Preserve these observations rather
			# than comparing them to a cold *browser* on a warmed server.
			return samples[1]["identity"]["version"]
		require(samples[0]["identity"] == samples[1]["identity"],
			"Mobile startup version drift after server initialization")
		if engine.endswith("chromium") and MODE == "candidate":
			first, second = [sample["startup"][0] for sample in samples]
			require(first["source"] == "network" and second["source"] == "cache" and
				second["bytes"] == 0, "Candidate warm cache failure: " + json.dumps(samples))
			require(all(first[k] == second[k] for k in ("version", "lang", "skin")),
				"Unstable candidate public URL")
		return samples if return_samples else samples[0]["identity"]["version"]
	finally:
		context.close()


def validate_startup_content_change(browser_type, device):
	"""Versioned bundle identity after a real source change, with fresh registries."""
	source = Path(os.environ["MINERVA_CI_STARTUP_SOURCE"]).resolve(strict=True)
	require(source.name == "mobile.startup.exports.js" and
		source.parent.parent.name == "MobileFrontend",
		"Unexpected disposable MobileFrontend source path")
	original = source.read_bytes()
	marker = b"\nwindow.__wdMobileStartupVersionProbe = 'changed';\n"
	require(marker not in original, "Unexpected preexisting probe")
	browser = browser_type.launch(headless=True)
	try:
		before = startup_sequence(browser, device, "android-chromium", False, "en",
			return_samples=True)
		try:
			source.write_bytes(original + marker)
			# Use a fresh browser context to model acquisition of the updated
			# startup registry. Do not bypass cache for the actual module.
			# This does not measure when an existing registry expires.
			after = startup_sequence(browser, device, "android-chromium", False, "en",
				expected_probe="changed", return_samples=True)
			require(before[0]["identity"]["version"] != after[0]["identity"]["version"],
				"Changed script did not invalidate the registered module version")
			require(before[0]["startup"][0]["version"] != after[0]["startup"][0]["version"],
				"Changed script did not invalidate the standalone bundle URL")
			print("PASS real mobile.startup content change, new registry and HTTP bundle, warm reuse",
				flush=True)
		finally:
			source.write_bytes(original)
	finally:
		browser.close()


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
	expected = 250 if MODE == "pinned" else 100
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
		anonymous_versions = run_bundle_sequence(browser, device, engine, False)
		authenticated_versions = run_bundle_sequence(browser, device, engine, True)
		require(anonymous_versions == authenticated_versions,
			"Public module versions depend on the user identity")
		for language in ("fr", "en"):
			# A single pair can reuse an HTTP-cached version while the
			# disposable server is still learning indirect file dependencies.
			# Keep that pair as evidence, then require THREE independent
			# fresh browser contexts to agree, with strict within-pair checks.
			startup_sequence(browser, device, engine, False, language, prime=True)
			primed = startup_sequence(browser, device, engine, False, language)
			anon = startup_sequence(browser, device, engine, False, language)
			auth = startup_sequence(browser, device, engine, True, language)
			require(primed == anon == auth,
				"mobile.startup version changed after server initialization or differs by user")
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
		print('STAGE ' + MODE + ' ' + engine + ' api-login', flush=True)
		login(context)
		# Use the actual Core boot and integrated provider, not a mocked
		# ResourceLoader. The first editor is well outside the lazy margin.
		offscreen_url = BASE + "/index.php?title=" + quote(
			"Special:FormEdit/CI Offscreen/CI offscreen " + MODE + " " + engine, safe=":/"
		) + "&useskin=minerva"
		response = page.goto(offscreen_url, wait_until="domcontentloaded", timeout=45000)
		require(response is not None and response.status == 200, "Offscreen form failed")
		page.wait_for_function("""() => window.mw &&
			mw.loader.getState('ext.wikidebates.boot.minerva') === 'ready' &&
			mw.loader.getState('ext.veforall.main') === 'ready' &&
			mw.loader.getState('ext.pageforms.main') === 'ready'""", timeout=25000)
		offscreen = page.locator("#pfForm textarea.visualeditor").first
		offscreen.wait_for(state="attached", timeout=15000)
		page.wait_for_function("""() => {
			const el = document.querySelector('#pfForm textarea.visualeditor');
			return el && el.getBoundingClientRect().top > innerHeight + 240;
		}""", timeout=15000)
		# Allow the initial observer/boot callbacks to run, without scrolling.
		page.wait_for_timeout(500)
		state = page.evaluate("""() => ({
			lazy: mw.config.get('wgVEForAllLazyPageForms'),
			core: mw.loader.getState('ext.visualEditor.core'),
			article: mw.loader.getState('ext.visualEditor.mobileArticleTarget'),
			target: !!jQuery('#pfForm textarea.visualeditor').first().data('veForAllTarget')
		})""")
		require(state == {"lazy": True, "core": "registered", "article": "registered", "target": False},
			"Offscreen editor unexpectedly initialized: " + json.dumps(state))
		offscreen.scroll_into_view_if_needed(timeout=15000)
		offscreen.tap(timeout=15000)
		page.wait_for_function("""() => !!jQuery('#pfForm textarea.visualeditor').first()
			.data('veForAllTarget') && typeof ve.ui.MobileWindowManager === 'function' &&
			!!document.querySelector('#pfForm .ve-ui-toolbar')""", timeout=20000)
		require(page.evaluate("() => mw.loader.getState('ext.visualEditor.mobileArticleTarget')") == "registered",
			"Embedded editor should not need article target")
		print("PASS real offscreen mobile VE deferral and on-demand toolbar", flush=True)
		# Exercise the exact candidate through real remote autocomplete and save.
		category_target = "CI category saved " + MODE + " " + engine
		category_url = BASE + "/index.php?title=" + quote(
			"Special:FormEdit/CI Category/" + category_target, safe=":/"
		) + "&useskin=minerva"
		response = page.goto(category_url, wait_until="domcontentloaded", timeout=45000)
		require(response is not None and response.status == 200, "Category form failed")
		field = page.locator('#pfForm select[data-wd-category-title="v2"]')
		field.wait_for(state="attached", timeout=15000)
		require(field.locator("option").evaluate_all("(options) => options.map(o => o.value)") ==
			["CI category source"], "Initial category catalogue was not limited to selected values")
		page.wait_for_function("""() => {
			const el = document.querySelector('#pfForm select[data-wd-category-title="v2"]');
			return el && window.jQuery && !!jQuery(el).data('select2');
		}""", timeout=15000)
		choice = page.locator("#pfForm .select2-selection__choice__remove").first
		choice.click(timeout=15000)
		search = page.locator("#pfForm .select2-search__field").first
		search.click(timeout=15000)
		with page.expect_response(lambda response: "action=pfautocomplete" in response.url,
			timeout=15000) as autocomplete:
			search.fill("CI category target")
		require(autocomplete.value.status == 200, "Remote category autocomplete failed")
		result = page.locator(".select2-results__option").filter(has_text="CI category target label")
		result.first.click(timeout=15000)
		require(field.evaluate("(el) => Array.from(el.selectedOptions, o => o.value)") ==
			["CI category target; two"], "Displayed label was substituted for canonical title")
		marker_value = page.locator('#pfForm input[name="CI Category[map_field][Page]"]').input_value()
		require(marker_value == "wd-category-title-v2", "Canonical category marker was not confirmed")
		# Select2 can keep the mobile results dropdown open after a selection.
		# Dismiss it with an ordinary outside tap before tapping Save.
		page.locator("#pfForm th").first.tap(timeout=15000)
		page.wait_for_function("() => !document.querySelector('.select2-container--open')",
			timeout=15000)
		page.wait_for_function("""() => window.jQuery &&
			jQuery('#pfForm').data('pfSubmitBound') === true""", timeout=15000)
		category_save = page.locator("#pfForm [name='wpSave']").first
		print("CATEGORY BEFORE SAVE " + json.dumps(category_save.evaluate("""el => ({
			tag: el.tagName, type: el.type, disabled: el.disabled,
			form: !!el.form, formValid: el.form && Array.from(el.form.elements).every(field => !field.validity || field.validity.valid),
			pending: !!jQuery('#pfForm').data('pfSubmissionPending')
		})""")), flush=True)
		category_save.tap(timeout=30000)
		category_content = None
		for _ in range(40):
			category_content = current_content(context, category_target)
			if category_content:
				break
			time.sleep(0.5)
		if not (category_content is not None and
			re.search(r"\|\s*Page\s*=\s*CI category target; two\s*(?:\||\}\})", category_content) and
			"CI category target label" not in category_content):
			state = page.evaluate("""() => ({
				pending: !!window.jQuery && !!jQuery('#pfForm').data('pfSubmissionPending'),
				submitted: !!window.jQuery && !!jQuery('#pfForm').data('submitted'),
				error: document.querySelector('#form_error_header')?.textContent || null,
				dropdown: !!document.querySelector('.select2-container--open')
			})""")
			raise AssertionError("Canonical category title was not saved: " + repr(category_content) +
				" form state=" + json.dumps(state) + " console=" + repr(console_errors[-8:]))
		print("PASS deferred category catalogue, actual remote selection and exact title save", flush=True)

		# Use the actual native provider (not pfautocomplete mocks), with
		# the same single-value schema as the eight live relation forms.
		for label, title in (("Semicolon", "CI native argument; two"),
			("At", "CI native argument@@@ three")):
			native_target = "CI native saved " + label + " " + MODE + " " + engine
			native_url = BASE + "/index.php?title=" + quote(
				"Special:FormEdit/CI Native " + label + "/" + native_target, safe=":/"
			) + "&useskin=minerva"
			response = page.goto(native_url, wait_until="domcontentloaded", timeout=45000)
			require(response is not None and response.status == 200, "Native title form failed")
			native_field = page.locator('#pfForm select[autocompletedatatype="page_titles"]')
			native_field.wait_for(state="attached", timeout=15000)
			require(native_field.locator("option").evaluate_all("(options) => options.map(o => o.value)") ==
				["CI native source"], "Native catalogue should be selected-only")
			page.wait_for_function("""() => {
				const el = document.querySelector('#pfForm select[autocompletedatatype="page_titles"]');
				return el && window.jQuery && !!jQuery(el).data('select2');
			}""", timeout=15000)
			require(native_field.evaluate("el => jQuery(el).data('select2').options.get('tokenSeparators')") == [],
				"Single native title must not tokenize its delimiter")
			page.locator("#pfForm .select2-selection__choice__remove").first.tap(timeout=15000)
			search = page.locator("#pfForm .select2-search__field").first
			search.tap(timeout=15000)
			with page.expect_response(lambda response: "action=pfautocomplete" in response.url and
				"page_titles=arguments" in response.url, timeout=15000) as autocomplete:
				search.fill(title)
			require(autocomplete.value.status == 200 and
				title in [item["title"] for item in autocomplete.value.json().get("pfautocomplete", [])],
				"Actual native provider did not return the literal title")
			page.locator(".select2-results__option").filter(has_text=title).first.tap(timeout=15000)
			require(native_field.evaluate("(el) => Array.from(el.selectedOptions, o => o.value)") == [title],
				"Native title selection changed its value")
			page.locator("#pfForm th").first.tap(timeout=15000)
			page.wait_for_function("() => !document.querySelector('.select2-container--open')", timeout=15000)
			page.wait_for_function("() => window.jQuery && jQuery('#pfForm').data('pfSubmitBound') === true",
				timeout=15000)
			page.locator("#pfForm [name='wpSave']").first.tap(timeout=30000)
			content = None
			for _ in range(40):
				content = current_content(context, native_target)
				if content:
					break
				time.sleep(0.5)
			require(content is not None and
				re.search(r"\|\s*Page\s*=\s*" + re.escape(title) + r"\s*(?:\||\}\})", content),
				"Native title not saved exactly: " + repr(content))
			response = page.goto(native_url, wait_until="domcontentloaded", timeout=45000)
			require(response is not None and response.status == 200, "Native title reopen failed")
			native_field = page.locator('#pfForm select[autocompletedatatype="page_titles"]')
			native_field.wait_for(state="attached", timeout=15000)
			require(native_field.locator("option").evaluate_all("(options) => options.map(o => o.value)") ==
				[title] and native_field.evaluate("(el) => Array.from(el.selectedOptions, o => o.value)") == [title],
				"Reopened native title was split or changed")
			print("PASS native single title autocomplete, save and reopen " + label, flush=True)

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
			if MODE == "candidate":
				validate_startup_content_change(p.chromium, p.devices["Pixel 7"])


if __name__ == "__main__":
	main()
