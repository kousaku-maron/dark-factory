"""What Bot Config shows and edits of sticky-fingers's config (orca/lib/automation_settings.py)."""
from automation_settings import AutomationSettingsSpec, SettingFieldSpec, reader
import sticky_fingers

SETTINGS = AutomationSettingsSpec(
    fields=(
        SettingFieldSpec(
            key="repositories",
            label="対象リポジトリ",
            group="general",
            field_type="string_list",
            default=(),
            required=True,
            item_pattern=sticky_fingers.REPO_RE.pattern,
            quote_string=False,
        ),
        SettingFieldSpec(
            key="wait_minutes",
            label="聞くまで待つ分数",
            hint="マージできる状態になってから、この分数がたつまでは聞かない。自動マージがこれから付く PR を聞かないため",
            group="general",
            field_type="number",
            default=sticky_fingers.DEFAULT_WAIT_MINUTES,
            min_value=0,
        ),
        SettingFieldSpec(
            key="merge_method",
            label="マージの方法",
            group="general",
            field_type="enum",
            default=sticky_fingers.MERGE_METHODS[0],
            options=sticky_fingers.MERGE_METHODS,
            option_labels={
                "merge": "マージコミットを作る (merge)",
                "squash": "1つのコミットにまとめる (squash)",
                "rebase": "コミットを並べ直す (rebase)",
            },
            quote_string=False,
        ),
    ),
    read_config=reader(sticky_fingers.parse_config, sticky_fingers.ConfigError),
)
