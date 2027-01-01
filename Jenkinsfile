// Jenkins CI entry point: checks pull requests that target dev or main. It deploys nothing.
pipeline {
    // The one agent of this Jenkins also runs the game's builds.
    agent { label 'battlefield-production' }

    options {
        buildDiscarder(logRotator(numToKeepStr: '20'))
        disableConcurrentBuilds()
        skipDefaultCheckout(true)
        timestamps()
        // The time limit sits on the stage: a pipeline-level limit would also count the wait for the lock.
    }

    stages {
        stage('Checkout') {
            when {
                anyOf {
                    changeRequest target: 'dev'
                    changeRequest target: 'main'
                }
            }
            steps {
                deleteDir()
                checkout scm
                script {
                    env.CI_WORK_ROOT = "${pwd(tmp: true)}/ordinalfrontier-infra"
                    env.TMPDIR = "${env.CI_WORK_ROOT}/tmp"
                    env.BATTLEFIELD_APPLICATION_DIR = "${env.CI_WORK_ROOT}/application"
                    sh 'mkdir -p "${TMPDIR}"'
                }
                // The game's Kubernetes files and settings, from the branch its changes land on first.
                dir(env.BATTLEFIELD_APPLICATION_DIR) {
                    git url: 'https://github.com/twhAuto/autonomous_battlefield.git', branch: 'dev', changelog: false, poll: false
                }
                // A file that both repositories hold belongs to this one. Without the game's copy, a check
                // fails if a script here still depends on it. The skills submodule is a folder, which rm refuses.
                sh 'git ls-files -z -- . ":!.agents/shared-skills" | (cd "${BATTLEFIELD_APPLICATION_DIR}" && xargs -0 rm -f --)'
            }
        }

        stage('Checks') {
            when {
                beforeOptions true
                anyOf {
                    changeRequest target: 'dev'
                    changeRequest target: 'main'
                }
            }
            options {
                // Shared with the game's pull requests, because either build can use every CPU.
                // Options wrap in the order written, so the time limit starts once the lock is held.
                lock(resource: 'battlefield-pr-verification')
                timeout(time: 30, unit: 'MINUTES')
            }
            parallel {
                stage('Infrastructure tests') {
                    steps {
                        sh './scripts/test/test-infra.sh'
                    }
                }
                stage('Policy, secrets and shared tools') {
                    steps {
                        sh 'python3 scripts/dev/shared-files.py check'
                        sh 'python3 scripts/test/test-doc-links.py'
                        sh 'python3 scripts/test/test-jenkins-jobs.py'
                        sh './scripts/ci/check-policy.sh'
                    }
                }
            }
        }
    }

    post {
        always {
            script {
                if (env.CI_WORK_ROOT) {
                    dir(env.CI_WORK_ROOT) { deleteDir() }
                }
            }
            archiveArtifacts artifacts: 'artifacts/**/*', allowEmptyArchive: true, fingerprint: true
        }
    }
}
