# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-10-08
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The "which tool answers which question" guide, shared by the
#              MCP server instructions and the usage rules installed for each
#              agent. Tool names are written bare (no mcp__cgh__
#              prefix) because each agent spells the MCP prefix differently.

from __future__ import annotations

SEARCH_GUIDE = """\
About the CODE:
  - Where is X defined ............. symbol_lookup(name)
  - A name you only half know ...... search_symbols(query)
  - Code described in words ........ fts_search(query), a sentence is fine
  - Starting a task ................ context_for_task(task)
  - Who calls X / what X calls ..... find_callers(name) / find_callees(name)
  - Every place a text occurs ...... pattern_search(pattern, glob?)
  - Files around a feature ......... domain_map(keyword)
  - What a file holds .............. file_summary(path)
  - Markdown docs .................. search_docs(query)
  - What breaks, what to test ...... find_callers(name), tests_for(path)

Notes from earlier sessions, NOT code:
  - knowledge_search(query): was this problem already solved? An empty
    result says nothing about the code.
  - memory_search(query): the user's agent memory. context_for_task also
    lists the matching plans.
  - resume(): reloads the last session. Call it at session start, unless
    the cgh header there says it is not needed.
"""
