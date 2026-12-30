# 提交者身份规范 / Commit identity

## 中文

本仓库是公开仓库。提交里的 author、committer 和 message 会永久留在公开历史中，所以这个仓库只接受一种维护者身份。

### 唯一允许的维护者身份

```
TJangun <91322917+TJangun@users.noreply.github.com>
```

提交的 author 与 committer 都必须是它。**不允许**出现公司邮箱、真实姓名或第二个个人邮箱，也不要把它们写进 commit message。

当前策略是维护者白名单：所有进入 `main` 的提交都必须是上面的身份。外部贡献先通过 issue / PR 讨论，合并时由维护者整理成自己的身份（或先修改本规范）。

### 为什么这么严

- Git 历史只追加：删文件不会删历史，改配置只影响下一次提交。
- GitHub 会把 author 邮箱写进 commit API、页面、fork 和第三方镜像；公开之后再清理，需要重写历史 + 强推，还可能被缓存。
- 公司邮箱会同时暴露雇主与真实身份，也容易被用于钓鱼和撞库。
- 邮箱不是密码，泄露不会直接丢账号；但它是最常见的身份关联入口，值得当作敏感信息处理。

### 公开历史是快照

公开 `main` 只保存重新生成的干净快照，不保存完整开发历史。本地可能留有旧身份提交的
私有历史分支与备份包（例如 `archive/private-history`、`.backup/`、
`backup-full-history`）；它们只供本地恢复使用，**绝不要推送**。不要执行
`git push --all`、`git push --mirror` 或推送私有备份分支和只存在于旧历史的 tag。

因此在本机旧仓库里运行 `python3 scripts/check_identity.py --all` 可能扫到未推送的
私有历史并报错，这是预期行为；CI 在只含公开 `main` 的全新克隆上运行 `--all`。
推送前检查请用 `python3 scripts/check_identity.py --range origin/main..HEAD`（pre-push
钩子会自动做）。

### 本地一次性设置

```bash
git config user.name  'TJangun'
git config user.email '91322917+TJangun@users.noreply.github.com'
git config core.hooksPath .githooks
```

前两条只作用于当前仓库，会覆盖全局 `user.name` / `user.email`。第三条让仓库自带的钩子生效。

### 自动检查

`.githooks/pre-commit`
- 检查 `git var GIT_AUTHOR_IDENT` 与 `GIT_COMMITTER_IDENT`。
- 不是允许身份就拒绝提交。

`.githooks/pre-push`
- 对每个将要推送的提交调用 `scripts/check_identity.py`。
- 检查 author、committer 和 commit message；任何非允许身份，或 message 里出现其他邮箱，都会让推送失败。

手动运行：

```bash
python3 scripts/check_identity.py --range origin/main..HEAD
python3 scripts/check_identity.py --range A..B
python3 scripts/check_identity.py --all          # CI 用
```

CI 在 `.github/workflows/identity.yml`：每次 push 跑一遍 `--all`。校验失败时**不会打印原始邮箱**，只报 commit 和字段，避免在公开日志里二次泄露。

### 发布

`python3 scripts/release.py --message "release: ..."` 会先跑测试、检查本地数据没有进入
版本控制，再把当前工作树相对 `origin/main` 的改动压成一个维护者身份的提交，只推送
`main`。先加 `--dry-run` 可以只做检查。

### 网页端提交

GitHub 网页编辑会用账号设置里的邮箱作为 author。到 **Settings → Emails**：

- 打开 **Keep my email addresses private**；
- 确认公司邮箱没有加入 GitHub 账号（包括 secondary email）。

如果账号主邮箱不是 noreply，网页提交会用它，本地钩子拦不住，只能靠账号设置和 CI 事后发现。最稳的做法是：不在 GitHub 账号里保存任何不想公开的邮箱。

### 如果已经泄露

1. 立即停止推送包含该提交的分支。
2. 用 `git filter-repo`（或 BFG）重写受影响提交的 author / committer，再强推。
3. 通知协作者重新 clone；GitHub 缓存与第三方镜像可能需要联系支持处理。
4. 若同一个邮箱还用于其他服务，检查异常登录与钓鱼邮件。

## English

This is a public repository. The author, committer, and message of a commit stay in public history forever, so the repository accepts exactly one maintainer identity:

```
TJangun <91322917+TJangun@users.noreply.github.com>
```

Both author and committer must use it. Do not use a company email, your real name, or a second personal email in any of these fields, and do not put them in commit messages. Every commit landing on `main` must use this identity; outside contributions are discussed through issues / PRs and re-authored under the maintainer identity when merged (or this policy is changed first).

The public `main` is a series of curated snapshot commits, not the full development history. Local private-history branches and bundles (for example `archive/private-history`, `.backup/`, `backup-full-history`) exist only for local recovery: never push them, and never run `git push --all`, `git push --mirror`, or push old private tags. A local `python3 scripts/check_identity.py --all` may therefore report un-pushed private history; that is expected. CI runs `--all` on a fresh clone containing only public `main`. Use `python3 scripts/check_identity.py --range origin/main..HEAD` before pushing (the pre-push hook does this automatically).

One-time local setup:

```bash
git config user.name  'TJangun'
git config user.email '91322917+TJangun@users.noreply.github.com'
git config core.hooksPath .githooks
```

Automated checks:

- `.githooks/pre-commit` reads `git var GIT_AUTHOR_IDENT` and `GIT_COMMITTER_IDENT`; a non-allowed identity rejects the commit.
- `.githooks/pre-push` runs `scripts/check_identity.py` over every outgoing commit, checking author, committer, and message emails.
- `.github/workflows/identity.yml` runs `python3 scripts/check_identity.py --all` on every push. Failures redact raw identities, so a public log does not leak the value it is rejecting.

`python3 scripts/release.py --message "release: ..."` runs tests, verifies local data is not tracked, squashes the tree since `origin/main` into one maintainer-authored snapshot commit, and pushes only `main`. Add `--dry-run` to check without changing anything.

Commits made in the GitHub web editor use the account email. In **Settings → Emails**, turn on **Keep my email addresses private** and keep any address you would not publish out of the GitHub account, including secondary emails. If something leaks: stop pushing that branch, rewrite the affected author/committer with `git filter-repo` or BFG, force-push, ask collaborators to re-clone, and check for unusual logins on services using the same address.
