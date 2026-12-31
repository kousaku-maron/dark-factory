# Finds the shapes of Blood code that compile and then do something else, because of open compiler bugs:
#
#   #5452  `?` or `try` in a function that returns Result or Option
#   #9078  a closure that fails, and @inline
#   #5652  a closure that returns a Result and uses `?`, which the check for #9078 finds too. The two forms tried with
#          0.0.26 did not compile.
#
#   awk -f check-blood-style.awk FILE...
#
# Prints one line for each and exits 1 when there is one. It reads text and not Blood: a closure counts when its
# parameters are on the line of its brace.

function report(what) { print FILENAME ":" FNR ": " what; bad = 1 }

FNR == 1 { shaped = 0; header = ""; depth = 0; closure = 0 }

{
  code = $0
  gsub(/"([^"\\]|\\.)*"/, "\"\"", code)
  sub(/\/\/.*/, "", code)
  gsub(/\?\?/, "", code)
  sub(/catch *\{/, "catch { .", code) # `catch { e => fail e }` is an arm and no closure
}

code ~ /@inline/ { report("@inline (#9078)") }

code ~ /^[ \t]*(pub |priv )?fn / { header = " "; shaped = 0 } # inside an impl, only the next fn or the } of the impl ends one
header != "" {
  header = header code
  if (code ~ /\{ *$|\}$/) {
    shaped = (header ~ /-> *(std\.)?(Result|Option)</)
    header = ""
  }
}
code ~ /^}/ { shaped = 0 }

shaped {
  body = code
  if (body ~ /^[ \t]*(pub |priv )?fn /) sub(/^[^{]*\{/, "", body)
  if (body ~ /\?|(^|[^a-z_])try([^a-z_]|$)/) report("? or try in a function that returns Result or Option (#5452)")
}

{
  rest = code
  while (match(rest, /[{}?]|(^|[^A-Za-z_.])fail([^A-Za-z_s]|$)/)) {
    token = substr(rest, RSTART, RLENGTH)
    rest = substr(rest, RSTART + (token ~ /fail/ ? RLENGTH - 1 : RLENGTH))
    if (token == "{") {
      depth++
      if (!closure && rest ~ /^ *(((mut|move) )?[a-z_][a-z0-9_]*(, *((mut|move) )?[a-z_][a-z0-9_]*)*|\([^)]*\)( *-> *[^={]*)?)? *=>/) closure = depth
    } else if (token == "}") {
      if (closure == depth) closure = 0
      depth--
    } else if (closure) {
      report("a closure that fails (#9078, #5652)")
    }
  }
}

END { exit bad }
