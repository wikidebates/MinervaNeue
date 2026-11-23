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
farm_sha=$(git -C "$farm" rev-parse HEAD)
pinned=$(git -C "$farm" ls-tree HEAD skins/MinervaNeue | awk '$1 == "160000" {print $3}')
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
echo "PINNED_MINERVA $pinned"
echo "CANDIDATE_MINERVA $(git -C "$fork" rev-parse HEAD)"

# Exact gitlinks, never remote branch heads. No private repo cloned from the farm.
git -C "$farm" -c url.https://github.com/.insteadOf=git@github.com: \
	submodule update --init --recursive --depth 1 -- \
	extensions/VisualEditor \
	extensions/VEForAll \
	extensions/MobileFrontend

for module in extensions/VisualEditor extensions/VEForAll extensions/MobileFrontend; do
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
wfLoadExtension( 'VEForAll' );
wfLoadExtension( 'PageFormsWikidebates' );
PHP
export MW_CONFIG_FILE="$config/LocalSettings.php"

# Validate both the exact deployed gitlink and the candidate fork code.
# A single Composer install and disposable SQLite wiki serve both variants.
for mode in pinned candidate; do
	if [[ "$mode" == "candidate" ]]; then
		mount_skin "$fork"
	fi
	echo "Testing $mode Minerva skin in disposable MediaWiki."
	vendor/bin/phpunit "$fork/tests/ci/PrivateFarmMinervaTest.php"
done


# Create pages only in the disposable SQLite installation through MediaWiki's
# native maintenance command. No public wiki credentials or API URLs are used.
php maintenance/run.php update --quick

cat <<'WIKI' | php maintenance/run.php edit --createonly 'Template:CI Mobile'
<includeonly><div class="ci-mobile-saved">{{{Name|}}}</div>
<div class="ci-mobile-rich">{{{Body|}}}</div></includeonly>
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
|}
{{{end template}}}
{{{standard input|save}}}
</includeonly>
WIKI

python3 -m venv "$lab/playwright-env"
"$lab/playwright-env/bin/python" -m pip install --disable-pip-version-check --no-input \
	'playwright==1.56.0'
if [[ "${MINERVA_CI_BROWSER:-chromium}" == "webkit" ]]; then
	# WebKit needs additional Linux libraries. Install these only in the
	# dedicated WebKit workflow, never during standard Minerva PR checks.
	"$lab/playwright-env/bin/python" -m playwright install --with-deps webkit
else
	"$lab/playwright-env/bin/python" -m playwright install chromium
fi

for mode in pinned candidate; do
	if [[ "$mode" == "pinned" ]]; then
		mount_skin "$lab/pinned-skin"
	else
		mount_skin "$fork"
	fi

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
	if ! timeout --signal=TERM --kill-after=5s 180s env MINERVA_CI_MODE="$mode" \
		"$lab/playwright-env/bin/python" "$fork/tests/ci/privateMobileBrowser.py"; then
		echo "Disposable MediaWiki HTTP log (last 100 lines):" >&2
		tail -n 100 "$lab/http-$mode.log" >&2
		exit 1
	fi
	kill -- "-$server_pid" 2>/dev/null || true
	wait "$server_pid" 2>/dev/null || true
	server_pid=""
done

echo "Private Minerva fork: pinned/candidate PHP and ${MINERVA_CI_BROWSER:-chromium} mobile browser smoke PASS."
