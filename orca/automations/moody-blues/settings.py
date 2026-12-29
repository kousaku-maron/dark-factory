"""What Bot Config shows and edits of moody-blues' config (orca/lib/automation_settings.py)."""
from automation_settings import AutomationSettingsSpec, SettingFieldSpec, WorkerModelsSpec, reader
import moody_blues
import commit_status
import pr_authors
import report_to
import reviews

REPORT_TO_LABELS = {
    report_to.NONE: "出さない (none)",
    report_to.GITHUB: "PR に出す (github)",
    report_to.NOTION: "Notion のページにする (notion)",
}


def _check_field(check, skill):
    review = reviews.load(skill) if skill in moody_blues.REVIEWS else None
    return SettingFieldSpec(
        key=f"checks.{check}",
        label=f"検証: {skill}（{'読むだけ' if review else 'pstack'}）",
        hint=review.settings_hint if review else None,
        group="checks",
        field_type="bool",
        default=moody_blues.DEFAULT_CHECKS[check],
        quote_bool=False,
    )


SETTINGS = AutomationSettingsSpec(
    fields=(
        SettingFieldSpec(
            key="repositories",
            label="対象リポジトリ",
            group="general",
            field_type="string_list",
            default=(),
            required=True,
            item_pattern=moody_blues.REPO_RE.pattern,
            quote_string=False,
        ),
        SettingFieldSpec(
            key="authors",
            label="対象の作者",
            hint="@me は自分です。ここに載せた相手の PR のコードは、この PC で動くことがあります。fork からの PR は、自分のものだけが"
                 "対象です。",
            group="general",
            field_type="string_list",
            default=pr_authors.DEFAULT_AUTHORS,
            item_pattern=pr_authors.AUTHOR_PATTERN,
            empty_removes_key=True,
        ),
        *(_check_field(check, skill) for check, skill in moody_blues.CHECK_TO_SKILL.items()),
        SettingFieldSpec(
            key="require_ci_green",
            label="CI 成功後に検証",
            group="general",
            field_type="bool",
            default=moody_blues.DEFAULT_REQUIRE_CI_GREEN,
            quote_bool=False,
        ),
        SettingFieldSpec(
            key="path_globs",
            label="対象パス",
            group="general",
            field_type="string_list",
            default=(),
            empty_removes_key=True,
        ),
        SettingFieldSpec(key="exclude.drafts", label="Draft PR を除外", group="exclude", field_type="bool", default=False),
        SettingFieldSpec(
            key="exclude.labels",
            label="除外ラベル",
            group="exclude",
            field_type="string_list",
            default=(),
            quote_string=False,
        ),
        SettingFieldSpec(
            key="exclude.branches",
            label="除外ブランチ",
            group="exclude",
            field_type="string_list",
            default=(),
            quote_string=False,
        ),
        SettingFieldSpec(
            key="max_parallel_workers",
            label="最大並列 Worker",
            group="general",
            field_type="number",
            default=moody_blues.DEFAULT_MAX_PARALLEL_WORKERS,
            min_value=1,
        ),
        SettingFieldSpec(
            key="crazy_diamond_outlook",
            label="crazy-diamond の状態の読み込み元",
            group="general",
            field_type="string",
            default="",
            empty_removes_key=True,
        ),
        SettingFieldSpec(
            key="report_to",
            label="レポートの出し先",
            hint="github は private のリポジトリだけで使えます。public のリポジトリがあると、検証が止まります。notion では、"
                 "下の2つも設定します。",
            group="general",
            field_type="enum",
            default=report_to.NONE,
            options=report_to.VALUES,
            option_labels=REPORT_TO_LABELS,
            quote_string=False,
        ),
        SettingFieldSpec(
            key="notion.link_name",
            label="Codex の Notion コネクタの名前",
            group="general",
            field_type="string",
            default="",
            empty_removes_key=True,
        ),
        SettingFieldSpec(
            key="notion.data_source",
            label="レポートを置く Notion の data source",
            hint="collection://<UUID> か、その UUID です。",
            group="general",
            field_type="string",
            default="",
            empty_removes_key=True,
        ),
        SettingFieldSpec(
            key="publish_commit_status",
            label="コミットステータスを書く",
            group="general",
            field_type="bool",
            default=moody_blues.DEFAULT_PUBLISH_COMMIT_STATUS,
            quote_bool=False,
        ),
        SettingFieldSpec(
            key="commit_status",
            label="コミットステータスの名前",
            group="general",
            field_type="string",
            default=moody_blues.DEFAULT_COMMIT_STATUS,
            pattern=commit_status.NAME_PATTERN,
            required=True,
        ),
        SettingFieldSpec(
            key="artifacts_dir",
            label="検証結果の保存先",
            group="general",
            field_type="string",
            default=moody_blues.DEFAULT_ARTIFACTS_DIR,
            required=True,
        ),
        SettingFieldSpec(
            key="state_dir",
            label="状態ディレクトリ",
            group="general",
            field_type="string",
            default=moody_blues.DEFAULT_STATE_DIR,
            required=True,
        ),
    ),
    read_config=reader(moody_blues.parse_config, moody_blues.ConfigError),
    worker_models=WorkerModelsSpec(moody_blues.parse_worker_models),
    exhaustive_sections=("checks",),
)
