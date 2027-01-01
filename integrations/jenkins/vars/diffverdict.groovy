// DiffVerdict pull request gate as a Jenkins shared library step.
//
// Setup: Manage Jenkins -> System -> Global Pipeline Libraries -> add a library named "diffverdict",
// Modern SCM -> Git -> this repository, Library Path "integrations/jenkins/". Then in a
// multibranch pipeline's Jenkinsfile (full example: examples/Jenkinsfile):
//
//   @Library('diffverdict') _
//   pipeline {
//     agent any
//     stages {
//       stage('DiffVerdict') {
//         when { changeRequest() }
//         steps { diffverdict(failOn: 'fail', tokenCredentialsId: 'github-token') }
//       }
//     }
//   }
//
// Options (all optional):
//   failOn              'fail' (default): FAIL fails the build, REVIEW marks it unstable.
//                       'review': REVIEW fails it too. 'never': report only.
//   path                vendored copy (folder with diffverdict/), used if it exists (default tools/diffverdict)
//   source              pip spec instead. With neither, the step installs git+https://github.com/diffverdict/diffverdict.git@v7.11.0
//   base                base revision when not building a PR (e.g. 'origin/main')
//   args                extra `diffverdict ci` flags, e.g. '--config ci/diffverdict.toml'
//   tokenCredentialsId  "Secret text" credential for the PR comment on GitHub, GitLab, Bitbucket or Gitea
//   tokenVariable       env var it is exposed as (default: picked from CHANGE_URL's host)
//   junit               publish the JUnit report (default true)
//   warningsNg          also record the SARIF report with the Warnings Next Generation plugin (default false)
//   python              Python 3.11+ interpreter (default python3)
//
// Returns the decision: 'pass', 'review', 'fail' or 'skipped'. Needs a Unix agent with git.
def call(Map cfg = [:]) {
    String failOn = cfg.get('failOn', 'fail')
    String base = cfg.get('base', '')
    if (!env.CHANGE_ID && !base) {
        echo 'DiffVerdict: not a pull request build and no base given; skipping'
        return 'skipped'
    }
    String tokenVariable = cfg.get('tokenVariable', '') ?: tokenVariableFor(env.CHANGE_URL ?: '')
    List<String> vars = [
        "MG_FAIL_ON=${failOn}",
        "MG_PATH=${cfg.get('path', 'tools/diffverdict')}",
        "MG_SOURCE=${cfg.get('source', '')}",
        "MG_BASE=${base}",
        "MG_ARGS=${cfg.get('args', '')}",
        "MG_PYTHON=${cfg.get('python', 'python3')}",
    ]
    // single-quoted: values reach the shell as variables, never spliced into the script
    String script = '''
        set -eu
        if [ -n "$MG_SOURCE" ]; then
          "$MG_PYTHON" -m pip install --quiet --user --disable-pip-version-check "$MG_SOURCE"
        elif [ -d "$WORKSPACE/$MG_PATH/diffverdict" ]; then
          export PYTHONPATH="$WORKSPACE/$MG_PATH"
        elif ! "$MG_PYTHON" -P -c "import diffverdict" 2>/dev/null; then
          "$MG_PYTHON" -m pip install --quiet --user --disable-pip-version-check "git+https://github.com/diffverdict/diffverdict.git@v7.11.0"
        fi
        if [ -n "${CHANGE_TARGET:-}" ]; then
          git fetch --no-tags origin "+refs/heads/$CHANGE_TARGET:refs/remotes/origin/$CHANGE_TARGET" || true
        fi
        set -- ci --platform jenkins --fail-on never --markdown diffverdict.md \
               --junit diffverdict-junit.xml --sarif diffverdict.sarif
        [ -z "$MG_BASE" ] || set -- "$@" --base "$MG_BASE"
        # shellcheck disable=SC2086 # extra flags are split on purpose
        "$MG_PYTHON" -P -m diffverdict "$@" $MG_ARGS
    '''
    int code = 0
    withEnv(vars) {
        if (cfg.tokenCredentialsId) {
            withCredentials([string(credentialsId: cfg.tokenCredentialsId, variable: tokenVariable)]) {
                code = sh(script: script, returnStatus: true)
            }
        } else {
            code = sh(script: script, returnStatus: true)
        }
    }
    archiveArtifacts artifacts: 'diffverdict.md,diffverdict.sarif,diffverdict-junit.xml', allowEmptyArchive: true
    if (code != 0) {
        error("DiffVerdict could not run (exit ${code}); see the log above")
    }
    if (cfg.get('junit', true)) {
        junit testResults: 'diffverdict-junit.xml', allowEmptyResults: true, skipMarkingBuildUnstable: true
    }
    if (cfg.get('warningsNg', false)) {
        recordIssues(tools: [sarif(pattern: 'diffverdict.sarif', id: 'diffverdict', name: 'DiffVerdict')])
    }
    String decision = parseDecision(readFile('diffverdict.md'))
    if (failOn != 'never') {
        if (decision == 'fail' || (decision == 'review' && failOn == 'review')) {
            error("DiffVerdict: ${decision.toUpperCase()} (report: diffverdict.md)")
        }
        if (decision == 'review') {
            unstable('DiffVerdict: this change needs a human review before merging (report: diffverdict.md)')
        }
    }
    return decision
}

@NonCPS
private static String parseDecision(String markdown) {
    def m = markdown =~ /\*\*(PASS|REVIEW|FAIL)\*\*/
    return m.find() ? m.group(1).toLowerCase() : 'fail'
}

@NonCPS
private static String tokenVariableFor(String url) {
    if (url.contains('/-/merge_requests/')) return 'DIFFVERDICT_GITLAB_TOKEN'
    if (url.contains('bitbucket.org/')) return 'DIFFVERDICT_BITBUCKET_TOKEN'
    if (url.contains('/pulls/')) return 'DIFFVERDICT_GITEA_TOKEN'
    return 'DIFFVERDICT_GITHUB_TOKEN'
}
