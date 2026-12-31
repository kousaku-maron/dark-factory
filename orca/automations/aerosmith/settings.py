"""What Bot Config shows and edits of aerosmith's config (orca/lib/automation_settings.py)."""
from automation_settings import AutomationSettingsSpec, SettingFieldSpec, WorkerModelsSpec, reader
import aerosmith
import pr_authors

SOURCE_FIELD = SettingFieldSpec(
    key="source",
    label="issue を拾う先",
    group="general",
    field_type="enum",
    default=aerosmith.NOTION,
    options=aerosmith.SOURCES,
    option_labels={aerosmith.NOTION: "Notion (notion)", aerosmith.GITHUB: "GitHub (github)"},
    option_descriptions={
        aerosmith.NOTION: "チケットと、そこに書かれた issue を拾う。先に設定ファイルへ codex と notion を書いておく。"
                          "動かし始めた bot で変えると、bot は止まる",
        aerosmith.GITHUB: "対象リポジトリの issue を直接拾う。設定ファイルの codex・notion・jev・adapter はコメントになる。"
                          "動かし始めた bot で変えると、bot は止まる",
    },
    comments_out={aerosmith.NOTION: ("issues",), aerosmith.GITHUB: aerosmith.NOTION_ONLY},
    quote_string=False,
)

MERGE_LABELS = {
    "draft": "統合: Draft PR",
    "review": "統合: レビュー中 PR",
    "approved": "統合: 承認済み PR",
}

AUTHORS_FIELD = SettingFieldSpec(
    key="issues.authors",
    label="信じる作者",
    group="issues",
    field_type="string_list",
    default=pr_authors.DEFAULT_AUTHORS,
    item_pattern=pr_authors.AUTHOR_PATTERN,
    empty_removes_key=True,
)

ASSIGNEE_FIELD = SettingFieldSpec(
    key="issues.assignee",
    label="担当者",
    group="issues",
    field_type="string",
    default="",
    hint="この人が担当の issue だけを拾います。空なら、だれが担当かを見ません。",
    pattern=pr_authors.AUTHOR_PATTERN,
)

SKIP_TITLES_FIELD = SettingFieldSpec(
    key="issues.skip_titles",
    label="拾わない題名（完全一致）",
    group="issues",
    field_type="string_list",
    default=(),
)

JEV_FIELDS = (
    SettingFieldSpec(
        key="jev.enabled",
        label="Jev ラベル判定",
        group="jev",
        field_type="bool",
        default=False,
        quote_bool=False,
    ),
    SettingFieldSpec(
        key="jev.timeout_seconds",
        label="Jev タイムアウト (秒)",
        group="jev",
        field_type="number",
        default=aerosmith.JEV_TIMEOUT_SECONDS,
        min_value=1,
    ),
    SettingFieldSpec(
        key="jev.api_key_file",
        label="Jev API キーファイル",
        group="jev",
        field_type="string",
        default=aerosmith.JEV_KEY_FILE,
    ),
)

NOTION_FIELDS = (
    SettingFieldSpec(
        key="notion.exclude_statuses",
        label="除外ステータス",
        group="notion",
        field_type="string_list",
        default=(),
        quote_string=False,
    ),
    SettingFieldSpec(
        key="notion.url_properties",
        label="URL プロパティ",
        group="notion",
        field_type="string_list",
        default=(),
    ),
    SettingFieldSpec(
        key="notion.data_source_id",
        label="Notion Data Source ID",
        group="notion",
        field_type="string",
        default="",
        required=True,
    ),
    SettingFieldSpec(
        key="notion.assignee_user_id",
        label="担当者 User ID",
        group="notion",
        field_type="string",
        default="",
        hint="この人が担当のチケットだけを拾います。空なら、だれが担当かを見ずに拾います。動いている bot で空にする前に、"
             "README の手順で、今あるチケットを基準線に記録してください。",
    ),
    SettingFieldSpec(key="adapter", label="カスタムアダプタ", group="general", field_type="string", default=""),
)


def fields_of(source: str) -> tuple[SettingFieldSpec, ...]:
    on_notion = source == aerosmith.NOTION
    return (
        SOURCE_FIELD,
        SettingFieldSpec(
            key="repository",
            label="対象リポジトリ",
            group="general",
            field_type="string",
            default="",
            required=True,
        ),
        *(() if on_notion else (AUTHORS_FIELD, ASSIGNEE_FIELD, SKIP_TITLES_FIELD)),
        *(
            SettingFieldSpec(
                key=f"merge.{state}",
                label=MERGE_LABELS[state],
                group="merge",
                field_type="enum",
                default=aerosmith.DEFAULT_MERGE[source][state],
                options=(aerosmith.AUTO, aerosmith.ASK),
                option_labels={aerosmith.AUTO: "自動 (auto)", aerosmith.ASK: "確認 (ask)"},
            )
            for state in aerosmith.MERGE_STATES
        ),
        *(JEV_FIELDS if on_notion else ()),
        SettingFieldSpec(
            key="max_parallel_workers",
            label="最大並列 Worker",
            group="general",
            field_type="number",
            default=aerosmith.DEFAULT_MAX_PARALLEL_WORKERS,
            min_value=1,
        ),
        SettingFieldSpec(
            key="post_fix_comments",
            label="既存 PR に修正箇所をコメント",
            group="general",
            field_type="bool",
            default=False,
            quote_bool=False,
        ),
        *(NOTION_FIELDS if on_notion else ()),
        SettingFieldSpec(
            key="state_dir",
            label="状態ディレクトリ",
            group="general",
            field_type="string",
            default=aerosmith.DEFAULT_STATE_DIR,
        ),
    )


SETTINGS = AutomationSettingsSpec(
    fields=fields_of(aerosmith.NOTION),
    fields_for=lambda data: fields_of(
        aerosmith.GITHUB if data.get("source") == aerosmith.GITHUB else aerosmith.NOTION),
    read_config=reader(aerosmith.parse_config, aerosmith.ConfigError),
    worker_models=WorkerModelsSpec(aerosmith.parse_worker_models),
)
