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

fork="$GITHUB_WORKSPACE"
test -f "$fork/skin.json"
test -d "$fork/.git"

lab=$(mktemp -d "$RUNNER_TEMP/wikidebates-private-minerva-XXXXXX")
trap 'rm -rf "$lab"' EXIT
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
	submodule update --init --depth 1 -- \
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

echo "Private fork, pinned farm, VEForAll, PageForms and MobileFrontend smoke: PASS."
