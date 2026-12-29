"""The Japanese names of a report's page in Notion: the columns of the data source, and the values of the two that have a
fixed list. The owner makes the columns with these names. Python standard library only.
"""

TITLE = "タイトル"  # title
REPOSITORY = "リポジトリ"  # text
PR_URL = "PR の URL"  # url
COMMIT = "コミット"  # text
KIND = "種類"  # select
RESULT = "結果"  # select
BLOCKING = "マージを止める指摘"  # number

# KIND
VERIFICATION = "検証"
TRIAGE = "判断"

# RESULT
PASSED = "合格"
FAILED = "不合格"
WAITS_FOR_OWNER = "判断待ち"
UNDECIDED = "未対応あり"
DECIDED = "対応ずみ"
