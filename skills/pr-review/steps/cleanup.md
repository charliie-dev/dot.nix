# Step 7: cleanup; Step 8: optional PR comments

## Step 7

Run right after publishing (or after a cancel). Keep a worktree only when the user said they want
to work in it; tell them its path.

1. **Worktrees** (PR and range targets; local targets have none). For each `review_root` in the
   preparation state:

   ```bash
   python3 "$S/pr-review-targets.py" remove-worktree <<'JSON'
   {"repo": "<absolute checkout root>", "review_root": "<absolute review_root>",
    "preparation_path": "<path>"}
   JSON
   ```

   `"status": "OK"` → removed (an emptied `review-pr-<run_id>` parent goes too). `REFUSED` names
   why (`REMOVE_NOT_RECORDED`, `REMOVE_SYMLINK`, `REMOVE_NOT_A_WORKTREE`, …): report it and leave
   the path alone. Never run `git worktree remove` or `rm` on a review root yourself. A leftover
   from an earlier run (Step 2.5) is removed with the same call without `preparation_path`.
2. **Fork refs** this run created: `git -C <checkout> update-ref -d refs/remotes/origin/pr-review/pr-<N>`.
3. **Materials**:

   ```bash
   python3 "$S/pr-review-group-report.py" cleanup <<'JSON'
   {"run_id": "<run_id>", "keep": []}
   JSON
   ```

   `keep` lists file names the user asked to keep (`MATERIALS_PARTIALLY_RETAINED` then). The run
   state file `<…>/runs/<run_id>.json` stays as the record of the run.
4. Temp files this run created with `mktemp`: delete them.

Done when: every review root is removed or kept on request, and the cleanup results are reported.

## Step 8: Post comments (only on the user's explicit yes)

Not part of the default flow. `auto-fix`, the report, or an approval in an earlier run authorise
no code change, commit, push or PR comment. Ranges never post.

1. The user names which findings to post (by `F-NN`) and confirms posting.
2. Re-read the PR head (`gh pr view <URL> --json headRefOid`). When it moved since the review,
   say so and ask again before posting.
3. Before posting, re-check each chosen finding against 「沒做的部分」 and its unverified premises;
   never turn an unconfirmed point into a firm statement.
4. Post each chosen inline block's comment text with `**[Must Fix]**` / `**[Should Fix]**` /
   `**[Nice to Have]**` prepended (the PR author does not see the report table): inline through
   `gh api repos/<owner>/<repo>/pulls/<N>/comments` with `commit_id` = the reviewed head, `path`,
   `line`; a finding without a pinned line goes into one `gh pr comment <URL> --body-file <mktemp
   file>`.
5. Report what was posted, with the comment URLs.
