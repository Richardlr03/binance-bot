# 2. The paper/live stamp

**Decided:** December 2026, Phase 1

A paper program must never work on the live database, and the reverse. A wrong address in a settings
file would be enough to cause that, so the settings alone are not trusted.

- **Every database carries one row** that says *paper* or *live*, written when it is created. The
  database itself refuses to change, delete or add to it.
- **Every program compares it with its own setting first**, and stops if they differ. That includes
  the command that updates the tables, which would otherwise change the wrong database before anyone
  noticed.
- **Paper is the default** when the setting is missing, because a paper program can never place a
  real order.

This is one of several protections. The code that can place real orders arrives in Phase 5 as a
separate package that is not installed on this computer.
