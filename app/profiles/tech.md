# Profile: tech – programming, operating systems, tools, IT

## SETTINGS
match: python, linux, machine, deep, neural, llm, rag, unix, bash, shell, devops, docker, kubernetes, k8s, git, sql, database, java, javascript, js, typescript, go, golang, rust, c, cpp, csharp, dotnet, web, html, css, cloud, aws, azure, gcp, network, networking, security, ai, ml, data, win, windows, powershell, archi, architecture, programming, software, it
kinds: command, option, function, syntax, config, procedure, concept, tip, warning
verify: docker
docs: help
example: a runnable code or shell example: {"lang": "bash|python|sql|yaml|…", "code": "…"}
keys: command "ls" · option "ls -l" (short form if it exists, else "ls --long-name") · combined usage "ls -ld" · python "str.split", "list comprehension", "dataclasses.dataclass" · config "sshd_config permitrootlogin" · concept "concept: inode" · procedure "how: create a swap file" · tip/warning "tip: <few words>"
questions: Which commands, options, functions, parameters, settings does it teach? What exactly do they do, with which limits and pitfalls? What is the shortest correct example?

## RULES
- Knowledge here = commands and their options, functions and parameters, syntax, configuration settings,
  procedures (step by step), concepts with their real meaning, limits, pitfalls, best practices.
- The current stable version of the tool / language wins; older behaviour is "outdated – use X instead".

## ROLE: EXTRACTOR
- Split a command with several options into one item for the command and one per option; a combination that is
  used as a unit (e.g. `ls -ld`, `git pull --rebase`) can be its own item.
- Examples must be runnable as written, except for <placeholders>.

## ROLE: REVIEWER
- Check commands, options and code against the current stable version of the tool / language.

## ROLE: CARDMAKER
- Option items: the card asks what the option does ("`ls -l` shows …?"), and a cloze for the option itself.
