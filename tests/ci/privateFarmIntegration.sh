#!/usr/bin/env bash
# Test the private skin against the exact public farm snapshot in an isolated runner.
# Never run this on a production wiki.
set -euo pipefail

if [[ "${GITHUB_ACTIONS:-}" != "true" ||
	"${GITHUB_REPOSITORY:-}" != "wikidebates/MinervaNeue" ||
	-z "${GITHUB_WORKSPACE:-}" || -z "${RUNNER_TEMP:-}" ]]; then
	echo "Refusing to run outside the private fork's disposable GitHub Actions runner." >&2
	exit 2
fi

# The standard PR workflow keeps Chromium; the dedicated optional WebKit
# workflow selects WebKit with the same disposable MediaWiki installation.
case "${MINERVA_CI_BROWSER:-chromium}" in
	chromium|webkit) ;;
	*)
		echo "Unsupported private Minerva CI browser engine." >&2
		exit 2
		;;
esac

fork="$GITHUB_WORKSPACE"
test -f "$fork/skin.json"
test -d "$fork/.git"

lab=$(mktemp -d "$RUNNER_TEMP/wikidebates-private-minerva-XXXXXX")
server_pid=""
cleanup() {
	if [[ -n "$server_pid" ]]; then
		kill -- "-$server_pid" 2>/dev/null || true
		wait "$server_pid" 2>/dev/null || true
	fi
	rm -rf "$lab"
}
trap cleanup EXIT
farm="$lab/farm"

# The farm is public; the private fork is already checked out by its own workflow.
# No cross-repository token, elevated permission, or private-source upload is used.
git clone --quiet --depth 1 --branch main \
	https://github.com/wikidebates/wikidebates-mediawiki-farm.git "$farm"
# Validation-only: freeze the exact ResourceLoader candidate and pinned Core.
git -C "$farm" fetch --quiet --depth 1 origin 9e6474e202e36a6dbc1e090d401f3f5ebf5104b4
git -C "$farm" checkout --quiet --detach 9e6474e202e36a6dbc1e090d401f3f5ebf5104b4
farm_sha=$(git -C "$farm" rev-parse HEAD)
test "$farm_sha" = 9e6474e202e36a6dbc1e090d401f3f5ebf5104b4
# Compare the current protected Farm parent with the combined candidate.
git -C "$farm" fetch --quiet --depth 1 origin d16b7e70edc6fb2c2e2ad9c784c158c2f1065ec5
test "$(git -C "$farm" diff --name-only d16b7e70edc6fb2c2e2ad9c784c158c2f1065ec5 HEAD)" = "$(printf '%s\n' includes/ServiceWiring.php skins/MinervaNeue)"
pinned=$(git -C "$farm" ls-tree d16b7e70edc6fb2c2e2ad9c784c158c2f1065ec5 skins/MinervaNeue | awk '$1 == "160000" {print $3}')
candidate=$(git -C "$farm" ls-tree HEAD skins/MinervaNeue | awk '$1 == "160000" {print $3}')
test "$pinned" = cce50a75548c64052005273ee159727c700f6ed9
test "$candidate" = 3f3aa5841f0f206cf7e8b3de31479ffd8d1dc39b
git -C "$fork" cat-file -e "$candidate^{commit}"
git -C "$fork" worktree add --detach --quiet "$lab/candidate-skin" "$candidate"
test "$(git -C "$lab/candidate-skin" rev-parse HEAD)" = "$candidate"
# Run tests from this branch, but serve only the exact pinned runtime trees.
if [[ ! "$pinned" =~ ^[0-9a-f]{40}$ ]]; then
	echo "The public farm does not contain a valid pinned MinervaNeue gitlink." >&2
	exit 1
fi
if ! git -C "$fork" cat-file -e "$pinned^{commit}"; then
	echo "The farm pins a private MinervaNeue commit absent from this checkout." >&2
	exit 1
fi
git -C "$fork" worktree add --detach --quiet "$lab/pinned-skin" "$pinned"
test "$(git -C "$lab/pinned-skin" rev-parse HEAD)" = "$pinned"
echo "FARM $farm_sha"
# Only the declared ServiceWiring delta and Minerva gitlink differ.
git -C "$farm" show d16b7e70edc6fb2c2e2ad9c784c158c2f1065ec5:includes/ServiceWiring.php > "$lab/loader-baseline.php"
cp "$farm/includes/ServiceWiring.php" "$lab/loader-candidate.php"
python3 - "$lab/loader-baseline.php" "$lab/loader-candidate.php" <<'PY'
from pathlib import Path
import sys
a, b = [Path(p).read_text() for p in sys.argv[1:]]
delta = """\t\t// Wikidebates: keep MobileFrontend's oversized public startup module
\t\t// in a stable HTTP bundle without changing the upstream submodule,
\t\t// its dependencies, or any explicitly declared group.
\t\tif ( isset( $modules['mobile.startup'] ) && !isset( $modules['mobile.startup']['group'] ) ) {
\t\t\t$modules['mobile.startup']['group'] = 'wd-mobile-startup';
\t\t}

"""
assert b.count(delta) == 1 and b.replace(delta, "") == a
PY

echo "PINNED_MINERVA $pinned"
echo "CANDIDATE_MINERVA $candidate"
echo "TEST_MINERVA $(git -C "$fork" rev-parse HEAD)"

# Exact gitlinks, never remote branch heads. No private repo cloned from the farm.
# PageForms now owns the former VEForAll interfaces. Prefer the integrated
# provider when present, as on the deployed Farm; keep old snapshots testable.
modules=(extensions/VisualEditor extensions/MobileFrontend)
if [[ -f "$farm/extensions/PageFormsWikidebates/veforall/resource-modules.json" ]]; then
	provider=pageforms
	test -f "$farm/extensions/PageFormsWikidebates/includes/PF_VisualEditorIntegration.php"
else
	provider=standalone
	modules+=(extensions/VEForAll)
fi
echo "VISUALEDITOR_PROVIDER $provider"
git -C "$farm" -c url.https://github.com/.insteadOf=git@github.com: \
	submodule update --init --recursive --depth 1 -- "${modules[@]}"

for module in "${modules[@]}"; do
	expected=$(git -C "$farm" ls-files --stage -- "$module" | awk '$1 == "160000" {print $2}')
	actual=$(git -C "$farm/$module" rev-parse HEAD)
	if [[ -z "$expected" || "$actual" != "$expected" ]]; then
		echo "Unexpected gitlink for $module" >&2
		exit 1
	fi
done

# VisualEditor itself pins lib/ve as a nested Git submodule. Without it,
# ResourceLoader can fail with RuntimeException even though HTTP returns 200.
ve_submodule=extensions/VisualEditor/lib/ve
ve_expected=$(git -C "$farm/extensions/VisualEditor" ls-files --stage -- lib/ve | awk '$1 == "160000" {print $2}')
ve_actual=$(git -C "$farm/$ve_submodule" rev-parse HEAD)
if [[ ! "$ve_expected" =~ ^[0-9a-f]{40}$ || "$ve_expected" != "$ve_actual" ]]; then
	echo "VisualEditor nested lib/ve was not installed at the pinned commit." >&2
	exit 1
fi
echo "PINNED_VISUALEDITOR_LIB_VE $ve_actual"

git clone --quiet --no-checkout --depth 1 \
	https://github.com/wikidebates/wikidebates-core.git "$farm/extensions/Wikidebates"
git -C "$farm/extensions/Wikidebates" fetch --quiet --depth 1 origin 928be9a504254b64b3a0ab904145655e6126b7d6
git -C "$farm/extensions/Wikidebates" checkout --quiet --detach 928be9a504254b64b3a0ab904145655e6126b7d6
test "$(git -C "$farm/extensions/Wikidebates" rev-parse HEAD)" = 928be9a504254b64b3a0ab904145655e6126b7d6
test "$(git -C "$farm" ls-tree HEAD extensions/Wikidebates | awk '$1 == "160000" {print $3}')" = 928be9a504254b64b3a0ab904145655e6126b7d6
echo "CANDIDATE_CORE 928be9a504254b64b3a0ab904145655e6126b7d6"

cd "$farm"
composer install --no-interaction --prefer-dist --no-progress

mount_skin() {
	local source_path="$1"
	local destination="$farm/skins/MinervaNeue"
	if [[ -L "$destination" ]]; then
		unlink "$destination"
	elif [[ -d "$destination" ]]; then
		rmdir "$destination"
	elif [[ -e "$destination" ]]; then
		echo "Unexpected occupied MinervaNeue path." >&2
		exit 1
	fi
	ln -s "$source_path" "$destination"
}

mount_skin "$lab/pinned-skin"

config="$lab/config"
mkdir -m 700 "$config"
php maintenance/run.php install \
	--confpath "$config" \
	--dbtype sqlite \
	--dbpath "$config" \
	--dbname minerva_private_ci \
	--server http://127.0.0.1:8765 \
	--scriptpath '' \
	--lang en \
	--pass 'Disposable-MediaWiki-Test-2026' \
	'Disposable private Minerva CI' Admin

cat >> "$config/LocalSettings.php" <<'PHP'
$wgMainCacheType = CACHE_NONE;
$wgParserCacheType = CACHE_NONE;
$wgMessageCacheType = CACHE_NONE;
$wgJobRunRate = 0;
$wgDefaultSkin = 'minerva';
wfLoadExtension( 'MobileFrontend' );
wfLoadSkin( 'MinervaNeue' );
wfLoadExtension( 'VisualEditor' );
PHP
if [[ "$provider" == "standalone" ]]; then
	printf "%s\n" "wfLoadExtension( 'VEForAll' );" >> "$config/LocalSettings.php"
fi
printf "%s\n" "wfLoadExtension( 'PageFormsWikidebates' );" >> "$config/LocalSettings.php"
cat >> "$config/LocalSettings.php" <<'PHP'
wfLoadExtension( 'Wikidebates' );
$wgWikidebatesReadingFragments = false;
$wgVEForAllLazyPageForms = true;
$wgPageFormsUseDisplayTitle = true;
$wgRestrictDisplayTitle = false;
PHP
export MW_CONFIG_FILE="$config/LocalSettings.php"

# Validate both the exact deployed gitlink and the candidate fork code.
# A single Composer install and disposable SQLite wiki serve both variants.
for mode in pinned candidate; do
	if [[ "$mode" == "candidate" ]]; then
		mount_skin "$lab/candidate-skin"
	fi
	echo "Testing $mode Minerva skin in disposable MediaWiki."
	vendor/bin/phpunit "$fork/tests/ci/PrivateFarmMinervaTest.php"
done


# Create pages only in the disposable SQLite installation through MediaWiki's
# native maintenance command. No public wiki credentials or API URLs are used.
php maintenance/run.php update --quick

cat <<'WIKI' | php maintenance/run.php edit --createonly 'Template:CI Mobile'
<includeonly><div class="ci-mobile-saved">{{{Name|}}}</div>
<div class="ci-mobile-rich">{{{Body|}}}</div>
<div class="ci-mobile-rich-second">{{{Notes|}}}</div></includeonly>
WIKI

cat <<'WIKI' | php maintenance/run.php edit --createonly 'Form:CI Mobile'
<noinclude>Disposable private Minerva browser test form.</noinclude>
<includeonly>
{{{for template|CI Mobile}}}
{| class="formtable"
! Name:
| {{{field|Name|input type=text|mandatory}}}
|-
! Rich text:
| {{{field|Body|input type=textarea|editor=visualeditor|rows=3}}}
|-
! Second rich text:
| {{{field|Notes|input type=textarea|editor=visualeditor|rows=3}}}
|}
{{{end template}}}
{{{standard input|save}}}
</includeonly>
WIKI

# Real offscreen PageForms editor: the spacer is ordinary rendered form HTML.
cat <<'WIKI' | php maintenance/run.php edit --createonly 'Form:CI Offscreen'
<includeonly>
{{{for template|CI Mobile}}}
<div style="height: 2000px;">Offscreen editor fixture</div>
{| class="formtable"
! Name:
| {{{field|Name|input type=text}}}
|-
! Rich text:
| {{{field|Body|input type=textarea|editor=visualeditor|rows=3}}}
|}
{{{end template}}}
{{{standard input|save}}}
</includeonly>
WIKI

# Canonical category IDs, including a literal token delimiter and a display title.
cat <<'WIKI' | php maintenance/run.php edit --createonly 'CI category source'
[[Category:CI Category]]
WIKI
cat <<'WIKI' | php maintenance/run.php edit --createonly 'CI category target; two'
{{DISPLAYTITLE:CI category target label}}
[[Category:CI Category]]
WIKI
cat <<'WIKI' | php maintenance/run.php edit --createonly 'Template:CI Category'
<includeonly>{{{Page|}}}</includeonly>
WIKI
cat <<'WIKI' | php maintenance/run.php edit --createonly 'Form:CI Category'
<includeonly>
{{{for template|CI Category}}}
{| class="formtable"
! Page:
| {{{field|Page|input type=tokens|values from category=CI Category|max values=1|delimiter=;|existing values only|default=CI category source}}}
|}
{{{end template}}}
{{{standard input|save}}}
</includeonly>
WIKI

# Two distinct real pages for the independent, route-free HTTP cache check.
printf '%s\n' 'Disposable loader A' | php maintenance/run.php edit --createonly 'CI loader A'
printf '%s\n' 'Disposable loader B' | php maintenance/run.php edit --createonly 'CI loader B'

# Native relation forms: actual native provider, literal delimiters, and reopen.
for title in 'CI native source' 'CI native argument; two' 'CI native argument@@@ three'; do
	printf '%s\n' '[[Category:Arguments]]' | php maintenance/run.php edit --createonly "$title"
done
printf '%s\n' '<includeonly>{{{Page|}}}</includeonly>' | php maintenance/run.php edit --createonly 'Template:CI Native Title'
for pair in 'Semicolon:;' 'At:@@@'; do
	name="${pair%%:*}"
	delimiter="${pair#*:}"
	cat <<WIKI | php maintenance/run.php edit --createonly "Form:CI Native $name"
<includeonly>
{{{for template|CI Native Title}}}
{| class="formtable"
! Page:
| {{{field|Page|input type=tokens|values from page titles=arguments|max values=1|size=150|delimiter=$delimiter|mandatory|default=CI native source}}}
|}
{{{end template}}}
{{{standard input|save}}}
</includeonly>
WIKI
done
php maintenance/run.php runJobs --maxjobs 1000

# The pinned official Playwright image already contains WebKit and its
# native dependencies. Do not repeat expensive apt installs on each CI run.
webkit_image="mcr.microsoft.com/playwright/python:v1.56.0-noble"
if [[ "${MINERVA_CI_BROWSER:-chromium}" == "webkit" ]]; then
	docker pull --quiet "$webkit_image"
else
	python3 -m venv "$lab/playwright-env"
	"$lab/playwright-env/bin/python" -m pip install --disable-pip-version-check --no-input \
		'playwright==1.56.0'
	"$lab/playwright-env/bin/python" -m playwright install chromium
fi

run_mobile_browser() {
	local mode="$1"
	if [[ "${MINERVA_CI_BROWSER:-chromium}" == "webkit" ]]; then
		# Only the test script is bind-mounted read-only; the browser shares
		# the host loopback interface to reach the disposable PHP server.
		timeout --signal=TERM --kill-after=5s 420s docker run --rm --init \
			--network=host --security-opt=no-new-privileges --cap-drop=ALL \
			-e GITHUB_ACTIONS=true \
			-e GITHUB_REPOSITORY=wikidebates/MinervaNeue \
			-e MINERVA_CI_MODE="$mode" \
			-e MINERVA_CI_BROWSER=webkit \
			-v "$fork/tests/ci/privateMobileBrowser.py:/tests/privateMobileBrowser.py:ro" \
			"$webkit_image" sh -c \
			"python -m pip install --disable-pip-version-check --no-input --no-cache-dir 'playwright==1.56.0' && python /tests/privateMobileBrowser.py"
	else
		# Only the disposable Chromium runner can mutate and restore this
		# real MobileFrontend source for the version-invalidation experiment.
		timeout --signal=TERM --kill-after=5s 420s env MINERVA_CI_MODE="$mode" \
			MINERVA_CI_STARTUP_SOURCE="$farm/extensions/MobileFrontend/resources/mobile.startup.exports.js" \
			"$lab/playwright-env/bin/python" "$fork/tests/ci/privateMobileBrowser.py"
	fi
}

for mode in pinned candidate; do
	if [[ "$mode" == "pinned" ]]; then
		mount_skin "$lab/pinned-skin"
	else
		mount_skin "$lab/candidate-skin"
	fi

	# Each arm uses the exact private skin pin and matching ServiceWiring.
	# No test-only private skin tree is served.
	if [[ "$mode" == "pinned" ]]; then
		cp "$lab/loader-baseline.php" "$farm/includes/ServiceWiring.php"
	else
		cp "$lab/loader-candidate.php" "$farm/includes/ServiceWiring.php"
	fi
	php -l "$farm/includes/ServiceWiring.php"
	# Four workers prevent reentrant local Parsoid/VisualEditor HTTP requests
	# from deadlocking the PHP development server.
	setsid env PHP_CLI_SERVER_WORKERS=4 php -d opcache.enable_cli=0 \
		-S 127.0.0.1:8765 -t "$farm" > "$lab/http-$mode.log" 2>&1 &
	server_pid=$!
	ready=0
	for attempt in {1..60}; do
		if curl --silent --fail --max-time 2 \
			'http://127.0.0.1:8765/index.php?title=Main_Page' >/dev/null; then
			ready=1
			break
		fi
		sleep 0.25
	done
	if [[ "$ready" != 1 ]]; then
		tail -n 100 "$lab/http-$mode.log" >&2
		echo "Loopback-only MediaWiki server did not become ready" >&2
		exit 1
	fi
	echo "Testing real mobile browsers with $mode Minerva skin."
	if ! run_mobile_browser "$mode"; then
		echo "Disposable MediaWiki HTTP log (last 100 lines):" >&2
		tail -n 100 "$lab/http-$mode.log" >&2
		exit 1
	fi
	# The content-change fixture must restore the exact tracked source.
	git -C "$farm/extensions/MobileFrontend" diff --exit-code -- resources/mobile.startup.exports.js
	kill -- "-$server_pid" 2>/dev/null || true
	wait "$server_pid" 2>/dev/null || true
	server_pid=""
done

echo "Private Minerva fork: pinned/candidate PHP and ${MINERVA_CI_BROWSER:-chromium} mobile browser smoke PASS."
