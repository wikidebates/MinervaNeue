#!/usr/bin/env bash
# Private repository only. Test fixtures, never real wiki content or credentials.
set -euo pipefail
if [[ "${GITHUB_ACTIONS:-}" != true || "${GITHUB_REPOSITORY:-}" != wikidebates/MinervaNeue ||
      "${GITHUB_REF:-}" != refs/heads/lab/assessment-codex-66ec5a9a ||
      -z "${GITHUB_WORKSPACE:-}" || -z "${RUNNER_TEMP:-}" ]]; then
    echo 'Require the dedicated private assessment CI branch' >&2
    exit 2
fi
fork="$GITHUB_WORKSPACE"
mw="$fork/.assessment-lab/mediawiki"
farm="$fork/.assessment-lab/farm"
core="$mw/extensions/Wikidebates"
for pair in "$mw:$WD_ASSESSMENT_MW" "$farm:$WD_ASSESSMENT_FARM" "$core:$WD_ASSESSMENT_CORE"; do
    test "$(git -C "${pair%:*}" rev-parse HEAD)" = "${pair##*:}"
done
pinned=$(git -C "$farm" ls-tree HEAD skins/MinervaNeue | awk '$1 == "160000" {print $3}')
test "$pinned" = "$WD_ASSESSMENT_MINERVA"
for path in skins/Vector extensions/MobileFrontend extensions/Cite; do
    expected=$(git -C "$farm" ls-tree HEAD "$path" | awk '$1 == "160000" {print $3}')
    test -n "$expected"
    test "$(git -C "$mw/$path" rev-parse HEAD)" = "$expected"
done
test ! -e "$mw/LocalSettings.php"
test -f "$mw/vendor/autoload.php"
lab=$(mktemp -d "$RUNNER_TEMP/wda-private-XXXXXX")
server_pid=
cleanup() {
    if [[ -n "$server_pid" ]]; then kill "$server_pid" 2>/dev/null || true; wait "$server_pid" 2>/dev/null || true; fi
    git -C "$fork" worktree remove --force "$lab/skin" 2>/dev/null || true
    rm -rf "$lab"
}
trap cleanup EXIT
git -C "$fork" worktree add --quiet --detach "$lab/skin" "$pinned"
test "$(git -C "$lab/skin" rev-parse HEAD)" = "$pinned"
if [[ -d "$mw/skins/MinervaNeue" ]]; then rmdir "$mw/skins/MinervaNeue"; fi
test ! -e "$mw/skins/MinervaNeue"
ln -s "$lab/skin" "$mw/skins/MinervaNeue"
printf 'Core %s; exact private Minerva %s; farm %s\n' "$WD_ASSESSMENT_CORE" "$pinned" "$WD_ASSESSMENT_FARM"
mkdir -m 700 "$lab/config" "$lab/fragments"
cd "$mw"
php maintenance/run.php install --confpath "$lab/config" --dbtype sqlite --dbpath "$lab/config" \
    --dbname wda_private_ci --server http://127.0.0.1:8765 --scriptpath '' --lang fr \
    --pass 'Disposable-assessment-fixture-2026' 'Disposable private assessment' Admin
cat >> "$lab/config/LocalSettings.php" <<'PHP'
$wgMainCacheType = CACHE_NONE;
$wgParserCacheType = CACHE_NONE;
$wgMessageCacheType = CACHE_NONE;
$wgJobRunRate = 0;
$wgDefaultSkin = 'minerva';
$wgArticlePath = '/index.php?title=$1';
$wgScript = '/index.php';
$wgLoadScript = '/load.php';
$wgResourceBasePath = '';
$wgStylePath = '/skins';
$wgLocalStylePath = '/skins';
$wgExtensionAssetsPath = '/extensions';
$wgWikidebatesReadingCacheDirectory = getenv('WD_PRIVATE_ASSESSMENT_FRAGMENTS');
$wgWikidebatesReadingFragments = true;
$wgWikidebatesReadingPrewarm = false;
$wgWikidebatesDebateAssessmentEnabled = true;
$wgWikidebatesDebateAssessmentPilotTitles = [ 'WDA_fixture_debate' ];
wfLoadSkin( 'Vector' );
wfLoadSkin( 'MinervaNeue' );
wfLoadExtension( 'MobileFrontend' );
wfLoadExtension( 'Cite' );
wfLoadExtension( 'Wikidebates' );
PHP
export MW_CONFIG_FILE="$lab/config/LocalSettings.php"
export WD_PRIVATE_ASSESSMENT_FRAGMENTS="$lab/fragments"
php maintenance/run.php update --quick
for letter in A B; do
    printf '<h2 id="Summary">Résumé</h2>\nContenu fictif %s.\n<h2 id="Parent_debates">Débats parents</h2>\n[[WDA fixture debate]]\n[[Category:Arguments]]\n' "$letter" | php maintenance/run.php edit --createonly "WDA fixture $letter"
done
cat <<'WIKI' | php maintenance/run.php edit --createonly 'WDA fixture debate'
<div id="Argument_map" class="wk-arg-map--top">Carte fictive.</div>
<ul class="argument-list is-pro"><li id="Pro_argument_1" class="argument level-1"><div class="argument-title">[[WDA fixture A|Argument fictif A]]</div></li></ul>
<ul class="argument-list is-con"><li id="Con_argument_1" class="argument level-1"><div class="argument-title">[[WDA fixture B|Argument fictif B]]</div></li></ul>
<h2 class="wk-icon-selfeval">Testez-vous</h2>
Section de test fictive.
WIKI
printf 'Hors du périmètre fictif.\n' | php maintenance/run.php edit --createonly 'WDA fixture outside'
php -d zlib.output_compression=0 -S 127.0.0.1:8765 -t "$mw" >"$lab/http.log" 2>&1 &
server_pid=$!
mkdir -m 700 "$RUNNER_TEMP/wda-assessment-visual"
"$RUNNER_TEMP/wda-browser/bin/python" "$fork/tests/ci/privateAssessmentCodex.py" "$lab/config/wda_private_ci.sqlite" "$RUNNER_TEMP/wda-assessment-visual"
