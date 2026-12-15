# Security Policy

## Supported versions

Only the latest release and the `main` branch get fixes.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting: [Report a vulnerability](https://github.com/nsimic2022/localrag/security/advisories/new). You should get a reply within a week. Please give the version, the steps to reproduce and the impact.

## Security model

LocalRAG processes files you choose, on your own computer. Things worth knowing:

- **The control panel** listens on `127.0.0.1:8765` only and has no authentication. Do not expose that port with a proxy, port forwarding or `0.0.0.0`. Anyone who can reach it can run the pipeline's jobs.
- **Code examples from books are untrusted.** Destileria runs them only in Docker, with `--network none`, `--read-only`, `--cap-drop ALL`, `no-new-privileges`, a tmpfs work dir, and memory, CPU and PID limits. The encyclopedia does the same with `KNOWLEDGE_CODE_DOCKER=1` (**recommended**). With the default `0`, it runs Python examples **on your computer**: in a temporary folder, with `python -I`, a minimal environment and a time limit. Examples that touch the network, delete files, start processes or wait for input are skipped by a pattern filter. That filter is not a sandbox, so use Docker for books you don't fully trust.
- **Documents are untrusted input.** PDFs, EPUBs, HTML and notebooks are parsed with PyMuPDF, ebooklib and BeautifulSoup. Keep those packages up to date (`pip install -U -r app/requirements.txt`).
- **The LLM endpoint** receives book excerpts. If you point `JAN_API_URL` at a remote server, that text leaves your computer. `JAN_API_KEY` is read from the environment and never written to disk by LocalRAG.
- **Prompt injection:** a book's text can try to steer the LLM. LLM output is never executed outside the sandbox. Code repairs are accepted only when they keep the same tokens, and distilled items keep their sources so they can be reviewed.
