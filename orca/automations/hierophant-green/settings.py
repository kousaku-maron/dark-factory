"""What Bot Config shows and edits of hierophant-green's config (orca/lib/automation_settings.py)."""
from automation_settings import AutomationSettingsSpec, SettingFieldSpec, SettingsError
import hierophant


def read_config(text, _bot_home, path):
    try:
        return hierophant.parse_config(text, path)
    except hierophant.Problem as e:
        raise SettingsError(str(e)) from None


SETTINGS = AutomationSettingsSpec(
    fields=(
        SettingFieldSpec(
            key="reply_to_owner",
            label="デフォルト: 自分の投稿にも反応",
            hint="/emerald-splash でスレッドごとに変えられます。指定があればそちらが優先されます。",
            group="general",
            field_type="bool",
            default=False,
        ),
        SettingFieldSpec(
            key="ignore_users",
            label="無視するユーザー ID",
            group="general",
            field_type="string_list",
            default=(),
        ),
        SettingFieldSpec(
            key="max_active",
            label="最大アクティブスレッド",
            group="general",
            field_type="number",
            default=hierophant.DEFAULT_MAX_ACTIVE,
            min_value=1,
            quote_number=True,
        ),
        SettingFieldSpec(
            key="poll.quiet_after",
            label="静穏判定までの時間",
            group="poll",
            field_type="string",
            default="5m",
            pattern=r"^\d+[mhd]$",
        ),
        SettingFieldSpec(
            key="poll.quiet_every",
            label="静穏時の確認間隔",
            group="poll",
            field_type="string",
            default="5m",
            pattern=r"^\d+[mhd]$",
        ),
        SettingFieldSpec(key="slack.codex.home", label="Codex Home", group="slack", field_type="string", default=""),
    ),
    read_config=read_config,
)
