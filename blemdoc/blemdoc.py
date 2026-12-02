#!/usr/bin/env python3

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import NamedTuple

import click
import yaml
from click.shell_completion import CompletionItem
from pypdf import PdfReader, PdfWriter


CONFIG_DIR = Path.home() / ".config" / "blemdoc"
CONFIG_FILE = CONFIG_DIR / "blemdoc.yml"
HISTORY_FILE = CONFIG_DIR / "history.yml"  # values asked properties had, per property
HISTORY_MAX = 20
DEFAULT_TEMPLATE_PATH = str(CONFIG_DIR / "templates")
BLEMLI_PURPLE = "8C1AC4"

# Shared preamble, materialized as common.tex in the template base (once,
# never overwritten) so every template can \input{common}.
COMMON_TEX = r"""% blemdoc shared preamble — \input{common} from any template
% (TEXINPUTS includes the template base dir)
\usepackage{fontspec}
\usepackage{enumitem}
\usepackage{parskip}
\usepackage{longtable,booktabs,array}
\usepackage{calc} % pandoc table column widths use \real{}
\newcounter{none} % pandoc sets \LTcaptype{none} on uncaptioned tables
\usepackage{graphicx}

\setmainfont{JetBrainsMonoNL-Regular}[
  Extension=.ttf,
  Path=/Users/stephan/Library/Fonts/,
  BoldFont=JetBrainsMonoNL-Bold,
  ItalicFont=JetBrainsMonoNL-Italic,
  BoldItalicFont=JetBrainsMonoNL-BoldItalic,
]

\providecommand{\tightlist}{\setlength{\itemsep}{0pt}\setlength{\parskip}{0pt}}

% Keep list numbering in the same mono font and reduce indentation
\setlist[enumerate]{leftmargin=1.5em, labelsep=0.4em, font=\normalfont}
\setlist[itemize]{leftmargin=1.2em, labelsep=0.4em}

% Allow emergency line breaks for mono text
\sloppy
"""

# pandoc template syntax: $var$ for variables, $$ for literal $
DEFAULT_TEMPLATE = r"""\documentclass[a4paper,11pt]{article}
\usepackage{xcolor}
\usepackage{geometry}
\input{common}
\usepackage{hyperref}
\usepackage{titlesec}
\usepackage{fancyhdr}

\geometry{margin=2.5cm}

\definecolor{blemlipurple}{HTML}{""" + BLEMLI_PURPLE + r"""}

\hypersetup{
  colorlinks=true,
  linkcolor=blemlipurple,
  urlcolor=blemlipurple,
}

\titleformat{\section}{\large\bfseries\color{blemlipurple}}{}{0em}{}
\titleformat{\subsection}{\normalsize\bfseries\color{blemlipurple}}{}{0em}{}

$if(user)$
\pagestyle{fancy}
\fancyhf{}
\renewcommand{\headrulewidth}{0pt}
\fancyfoot[L]{\footnotesize\color{black!50}$user$}
\fancyfoot[R]{\footnotesize\color{black!50}\thepage}
$endif$

$if(title)$
\title{$title$}
$endif$
$if(author)$
\author{$author$}
$endif$
$if(date)$
\date{$date$}
$endif$

\begin{document}

$if(title)$
\maketitle
$if(user)$\thispagestyle{fancy}$endif$
$endif$

$body$

\end{document}
"""

DEFAULT_TEMPLATE_YML = """\
description: {name} template
# nup: 2x2
# pandoc_args: [--shift-heading-level-by=-1]  # leading "# heading" in the body = title
# aliases: {{from: sender, to: recipient}}      # frontmatter property aliases
# labels: {{birthdate: Geboren am}}             # mapping-form property -> "label value" lines
# files: [signature-image]                     # path properties: resolved (~, markdown dir, cwd, template dir), passed raw
# defaults per property live in defaults.yml: `blemdoc defaults set -t {name} KEY [VALUE...]`
"""


class Dumper(yaml.SafeDumper):
    """YAML with indented lists (as hand-written frontmatter usually has)."""
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def dump_yaml(data):
    return yaml.dump(data, Dumper=Dumper, allow_unicode=True, sort_keys=False)


def load_config():
    if CONFIG_FILE.exists():
        return yaml.safe_load(CONFIG_FILE.read_text()) or {}
    return {}


def save_config(config):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(yaml.dump(config, default_flow_style=False))


def get_template_base():
    config = load_config()
    if "template_path" not in config:
        click.echo("First run! Where should blemdoc store templates?")
        path = click.prompt("Template directory", default=DEFAULT_TEMPLATE_PATH)
        config["template_path"] = path
        save_config(config)
        click.echo(f"Saved config to {CONFIG_FILE}")
    return Path(config["template_path"]).expanduser()


def split_frontmatter(text):
    """(frontmatter dict, body) of a markdown text; unparsable frontmatter stays in the body."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    try:
        fm = yaml.safe_load(text[3:end]) or {}
    except yaml.YAMLError:
        return {}, text
    if not isinstance(fm, dict):
        return {}, text
    newline = text.find("\n", end + 1)
    body = text[newline + 1:] if newline != -1 else ""
    return fm, body


def read_frontmatter(md_path):
    """Extract YAML frontmatter from a markdown file."""
    return split_frontmatter(md_path.read_text(encoding="utf-8"))[0]


def defaults_file(base, template_name):
    return base / template_name / "defaults.yml"


def load_defaults(base, template_name):
    """Per-template property defaults; a null value = no default, asked when missing."""
    f = defaults_file(base, template_name)
    if f.exists():
        return yaml.safe_load(f.read_text()) or {}
    return {}


def save_defaults(base, template_name, defaults):
    defaults_file(base, template_name).write_text(dump_yaml(defaults))


def format_value(value):
    """Default value for display: strings as is, the rest as YAML."""
    if value is None:
        return "(asked)"
    if isinstance(value, str):
        return value
    dumped = yaml.safe_dump(value, allow_unicode=True, default_flow_style=True)
    return dumped.strip().removesuffix("...").strip()


def parse_values(values):
    """CLI words -> default: none = asked, one = YAML scalar, several = list."""
    def one(v):
        try:
            parsed = yaml.safe_load(v)
        except yaml.YAMLError:
            return v
        return v if isinstance(parsed, (dict, list)) else parsed
    parsed = [one(v) for v in values]
    if not parsed:
        return None
    return parsed[0] if len(parsed) == 1 else parsed


def load_history():
    if HISTORY_FILE.exists():
        return yaml.safe_load(HISTORY_FILE.read_text()) or {}
    return {}


def save_history(history):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(dump_yaml(history))


def remember(history, key, value):
    """Keep a property's value for later picks: most recent first, no duplicates."""
    values = [v for v in history.get(key) or [] if v != value]
    history[key] = [value, *values][:HISTORY_MAX]


def one_line(value):
    return ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)


def interactive_stdin():
    """Make prompts read from the terminal, even when markdown was piped in."""
    if sys.stdin.isatty():
        return True
    try:
        sys.stdin = open("/dev/tty")
    except OSError:
        return False
    return True


def ask(key, label, remembered=()):
    """Prompt for a property without default: pick a remembered value by number,
    or type a new one (one line = scalar, several = list)."""
    if not interactive_stdin():
        raise click.ClickException(
            f"{label}: '{key}' missing — set it in the frontmatter "
            f"or with `blemdoc defaults set`"
        )
    click.echo(f"{label}: {key}?")
    width = shutil.get_terminal_size().columns
    for i, value in enumerate(remembered, 1):
        line = f"  {i:>2}  {one_line(value)}"
        click.echo(line if len(line) <= width else line[: width - 1] + "…")
    pick = "number, or " if remembered else ""
    click.echo(f"  {pick}new value (one per line, empty line ends)")
    lines = []
    while True:
        line = click.prompt("", prompt_suffix="> ", default="", show_default=False)
        if not line:
            break
        if not lines and line.isdigit() and 1 <= int(line) <= len(remembered):
            return remembered[int(line) - 1]
        lines.append(line)
    if not lines:
        raise click.ClickException(f"{label}: '{key}' is required")
    return lines[0] if len(lines) == 1 else lines


def flatten(value, labels):
    """Mapping-form property -> lines: {name: X, birthdate: Y} -> [X, "Geboren am Y"]."""
    if not isinstance(value, dict):
        return value
    return [
        f"{labels[k]} {v}" if k in labels else str(v)
        for k, v in value.items() if v is not None
    ]


def resolve_file(value, markdown, template_dir):
    """Absolute path for a file property: ~, then relative to the markdown, cwd, template dir."""
    path = Path(os.path.expanduser(str(value)))
    if path.is_absolute():
        return str(path)
    for root in (markdown.parent, Path.cwd(), template_dir):
        if (root / path).exists():
            return str((root / path).resolve())
    return str(path)


def resolve_properties(fm, source, tmpl_yml, defaults, template_dir, history):
    """Frontmatter > defaults > ask (remembered values offered, used ones remembered).
    Returns (frontmatter, variables, asked): variables are file properties, passed
    raw to pandoc (-V) so paths are not escaped; asked are the prompted properties."""
    aliases = tmpl_yml.get("aliases") or {}
    labels = tmpl_yml.get("labels") or {}
    files = tmpl_yml.get("files") or []
    fm = dict(fm)
    for src, dst in aliases.items():
        if fm.get(dst) is None and src in fm:
            fm[dst] = fm.pop(src)
    asked = {}
    for key, default in defaults.items():
        if fm.get(key) is None:
            if default is None:
                asked[key] = ask(key, source.label, history.get(key) or [])
            fm[key] = default if default is not None else asked[key]
    for key in set(defaults) | set(aliases.values()):
        if isinstance(fm.get(key), dict):
            fm[key] = flatten(fm[key], labels)
    for key, default in defaults.items():
        if default is None:
            remember(history, key, fm[key])
    variables = {}
    for key in files:
        if fm.get(key) is not None:
            variables[key] = resolve_file(fm.pop(key), source.path, template_dir)
    return fm, variables, asked


class Source(NamedTuple):
    path: Path      # markdown to render
    label: str      # how prompts and messages name it
    out_dir: Path   # where NAME.pdf goes when rendering separately
    is_file: bool   # asked properties are saved back only into real files


def looks_like_path(text):
    return text.endswith((".md", ".markdown", ".txt")) or ("/" in text and " " not in text)


def input_sources(inputs, tmpdir):
    """FILE, literal markdown TEXT, or '-' / piped stdin, each as a Source."""
    if not inputs:
        if sys.stdin.isatty():
            raise click.UsageError("No input: give FILE, TEXT, '-' or pipe markdown in.")
        inputs = ("-",)
    sources, n = [], 0
    for inp in inputs:
        path = Path(inp)
        if inp != "-" and path.is_file():
            sources.append(Source(path, str(path), path.parent, True))
            continue
        if inp != "-" and looks_like_path(inp):
            raise click.ClickException(f"File not found: {inp}")
        n += 1
        text = sys.stdin.read() if inp == "-" else inp
        tmp = tmpdir / f"text-{n}.md"
        tmp.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
        sources.append(Source(tmp, "stdin" if inp == "-" else f"text {n}", Path.cwd(), False))
    return sources


def add_to_frontmatter(markdown, added):
    """Append properties to the markdown's frontmatter; the rest stays verbatim."""
    text = markdown.read_text(encoding="utf-8")
    block = dump_yaml(added)
    end = text.find("\n---", 3) if text.startswith("---") else -1
    if end == -1:
        text = "---\n" + block + "---\n\n" + text
    else:
        text = text[: end + 1] + block + text[end + 1:]
    markdown.write_text(text, encoding="utf-8")


def write_markdown(fm, body, path):
    """Markdown copy with the resolved frontmatter."""
    text = body
    if fm:
        text = "---\n" + dump_yaml(fm) + "---\n\n" + body
    path.write_text(text, encoding="utf-8")


def resolve_template_name(template_name, markdown):
    """Resolve template name from flag or frontmatter."""
    if template_name:
        return template_name
    fm = read_frontmatter(markdown)
    name = fm.get("template")
    if name:
        return name
    raise click.ClickException(
        "No template specified. Use -t or set 'template:' in frontmatter."
    )


def ensure_common(base):
    """Materialize the shared preamble once; never overwrite user edits."""
    common = base / "common.tex"
    if not common.exists():
        common.write_text(COMMON_TEX)


def load_template_yml(base, template_name):
    """Load template blemdoc.yml if it exists."""
    yml = base / template_name / f"{template_name}.blemdoc.yml"
    if yml.exists():
        return yaml.safe_load(yml.read_text()) or {}
    return {}


def template_names(base):
    """Names of all templates in the base directory."""
    if not base.is_dir():
        return []
    return sorted(
        d.name for d in base.iterdir()
        if d.is_dir() and (d / "template.tex").exists()
    )


def complete_template(ctx, param, incomplete):
    """Shell completion for -t: template names with descriptions."""
    # Read config directly — never prompt during completion.
    config = load_config()
    base = Path(config.get("template_path", DEFAULT_TEMPLATE_PATH)).expanduser()
    return [
        CompletionItem(
            name, help=load_template_yml(base, name).get("description") or None
        )
        for name in template_names(base)
        if name.startswith(incomplete)
    ]


PAPER_WIDTH_MM = {"a4paper": 210, "a5paper": 148, "a6paper": 105, "letterpaper": 215.9}

def nup_pdf(input_pdf, output_pdf, nup, duplex=False, delta=None, frame=False,
            margin=None, duplicate=False, pairs=None, paper="a4paper", true_size=False):
    """Tile pages n-up on a sheet (A4 by default) using pdfpages.

    duplex: source pages are front/back pairs (given as `pairs`, or derived
    from consecutive pages); output alternates front sheets and back sheets,
    back tiles column-mirrored so long-edge double-sided printing keeps each
    back aligned behind its front. Each card appears once. A last back sheet
    with nothing on it is dropped (front-only cards don't get an empty page);
    an empty back sheet in the middle stays, or the next front would land on
    the wrong side of its sheet.
    duplicate: fill every sheet with copies of a single page instead
    (e.g. 4 identical cards to cut and laminate); duplex stays aligned.
    delta: gutter between tiles, e.g. "10mm 10mm" (space to cut/laminate).
    frame: hairline cut guide around each tile.
    margin: outer sheet margin in mm, e.g. "7mm" (keeps cut guides printable).
    paper: sheet size, a LaTeX paper name (a4paper, a5paper, a6paper, letterpaper).
    true_size: tiles keep their own size, centered in their cells, instead of being
    scaled to fill the cells (e.g. one 85x120 card on an A5 sheet).
    """
    cols, rows = (int(n) for n in nup.lower().split("x"))
    per_sheet = cols * rows
    opts = [f"nup={nup}"]
    if frame:
        opts.append("frame")
    if delta:
        opts.append(f"delta={delta}")
    if true_size:
        opts.append("noautoscale")
    elif margin:
        m = float(str(margin).removesuffix("mm"))
        w = PAPER_WIDTH_MM[paper]
        opts.append(f"scale={(w - 2 * m) / w:.4f}")

    total = page_count(input_pdf)
    if duplex and pairs is None:
        pairs = duplex_pairs([total])
    blank = "{}"  # pdfpages empty slot
    if duplicate and duplex:
        entries = []
        for front, back in pairs:
            entries += [str(front)] * per_sheet
            entries += [str(back) if back else blank] * per_sheet
    elif duplicate:
        entries = [str(p) for p in range(1, total + 1) for _ in range(per_sheet)]
    elif duplex:
        # per_sheet cards per front/back sheet pair, back slots column-mirrored
        mirror = [r * cols + (cols - 1 - c) for r in range(rows) for c in range(cols)]
        entries = []
        for g in range(0, len(pairs), per_sheet):
            group = pairs[g:g + per_sheet]
            group += [None] * (per_sheet - len(group))
            entries += [str(card[0]) if card else blank for card in group]
            for m in mirror:
                card = group[m]
                entries.append(str(card[1]) if card and card[1] else blank)
    else:
        entries = None
    if entries and duplex and all(e == blank for e in entries[-per_sheet:]):
        # only a back sheet can be all blank (fronts always hold a card)
        entries = entries[:-per_sheet]
    pages_opt = f"pages={{{','.join(entries)}}}" if entries else "pages=-"

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        shutil.copy2(input_pdf, tmpdir / "input.pdf")
        tex = tmpdir / "nup.tex"
        tex.write_text(
            f"\\documentclass[{paper}]{{article}}\n"
            "\\usepackage{pdfpages}\n"
            "\\usepackage{xcolor}\n"
            "\\setlength{\\fboxrule}{0.2pt}\\setlength{\\fboxsep}{0pt}\n"
            "\\AtBeginDocument{\\color{black!40}}\n"
            "\\begin{document}\n"
            f"\\includepdf[{','.join(opts)},{pages_opt}]{{input.pdf}}\n"
            "\\end{document}\n"
        )
        result = subprocess.run(
            ["xelatex", "-interaction=nonstopmode", "nup.tex"],
            cwd=tmpdir, capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise click.ClickException(f"nup tiling failed:\n{result.stderr}")
        shutil.copy2(tmpdir / "nup.pdf", output_pdf)


# Lua filter: horizontal rule (---) becomes a page break
HRULE_FILTER = "function HorizontalRule() return pandoc.RawBlock('latex', '\\\\clearpage') end\n"


def run_pandoc(markdown, template_file, output, extra_args=()):
    """Run pandoc to render markdown to PDF."""
    template_dir = Path(template_file).parent
    # template dir first, then template base (for shared includes like common.tex)
    env = {**os.environ, "TEXINPUTS": f"{template_dir}:{template_dir.parent}:"}
    result = subprocess.run(
        [
            "pandoc", str(markdown),
            f"--template={template_file}",
            "--pdf-engine=xelatex",
            "-o", str(output),
            *extra_args,
        ],
        capture_output=True, text=True,
        env=env,
    )
    if result.returncode != 0:
        raise click.ClickException(f"pandoc failed:\n{result.stderr}")


def send_to_printer(pdf, duplex=False):
    """Queue the PDF via CUPS (double-sided, long edge, when the template is duplex)
    and warn if the printer won't actually print it.

    lp exits 0 as soon as the job is queued, even when the printer is
    unreachable — check the destination's state so a stuck queue is visible.
    lpstat labels are localized (macOS CUPS ignores LC_ALL), but the
    "label: value" shape and the state keywords themselves are not.
    """
    opts = ["-o", "sides=two-sided-long-edge"] if duplex else []
    result = subprocess.run(["lp", *opts, str(pdf)], capture_output=True, text=True)
    if result.returncode != 0:
        raise click.ClickException(f"lp failed: {result.stderr.strip()}")
    click.echo(result.stdout.strip())  # "request id is <dest>-<job> (1 file(s))"
    dflt = subprocess.run(["lpstat", "-d"], capture_output=True, text=True).stdout
    dest = dflt.rsplit(":", 1)[1].strip() if ":" in dflt else None
    if not dest:
        return
    state = subprocess.run(
        ["lpstat", "-l", "-p", dest], capture_output=True, text=True,
    ).stdout
    for reason in ("offline-report", "connecting-to-device", "media-empty",
                   "media-jam", "toner-empty", "marker-supply-empty"):
        if reason in state:
            click.secho(
                f"warning: printer {dest} reports {reason} — job queued but not printing",
                fg="yellow", err=True,
            )


def logged_in_user():
    """Full name of the logged-in user (falls back to the account name)."""
    result = subprocess.run(["id", "-F"], capture_output=True, text=True)
    return result.stdout.strip() or os.environ.get("USER", "")


def page_count(pdf):
    return len(PdfReader(str(pdf)).pages)


def merge_pdfs(pdf_paths, out_path):
    """Concatenate PDFs into one."""
    writer = PdfWriter()
    for path in pdf_paths:
        for page in PdfReader(str(path)).pages:
            writer.add_page(page)
    with open(out_path, "wb") as f:
        writer.write(f)


def duplex_pairs(counts):
    """(front, back) global page numbers for front/back pairs, one document
    per counts entry. An odd last page is a front without a back (None) —
    the imposition fills that slot with a pdfpages blank, never a physical
    padding page (xdvipdfmx chokes on content-less pypdf blank pages)."""
    pairs, offset = [], 0
    for n in counts:
        for p in range(1, n + 1, 2):
            pairs.append((offset + p, offset + p + 1 if p + 1 <= n else None))
        offset += n
    return pairs


def check_deps():
    missing = [name for name in ("pandoc", "xelatex") if not shutil.which(name)]
    if missing:
        raise click.ClickException(f"Missing dependencies: {', '.join(missing)}")


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
def blemdoc():
    """Render markdown files to PDF via LaTeX."""


@blemdoc.command()
@click.option("-t", "--template", "template_name", default=None, shell_complete=complete_template, help="Template name (or set 'template:' in frontmatter)")
@click.option("-o", "--output", type=click.Path(path_type=Path), default=None, help="Output PDF path (with several files: a directory, or the combined PDF)")
@click.option("-c", "--combine", is_flag=True, help="Merge several files into one PDF instead of one PDF per file")
@click.option("--nup", default=None, help="Tile sheets per page, e.g. 2x2")
@click.option("--duplicate", is_flag=True, help="Fill each nup sheet with copies of one page instead of distinct pages")
@click.option("--paper", type=click.Choice(["a4", "a5", "a6", "letter"]), default=None, help="Sheet size for nup tiling (default a4, or 'paper:' in the template yml)")
@click.option("--true-size", is_flag=True, help="Nup tiles keep their size instead of filling their cells")
@click.option("-p", "--print", "print_pdf", is_flag=True, help="Send the PDF to the default printer")
@click.option("--delete", is_flag=True, help="Delete the PDF after printing (needs --print)")
@click.option("--show", is_flag=True, help="Open the PDF after rendering")
@click.argument("inputs", nargs=-1, metavar="[FILE|TEXT|-]...")
def render(template_name, output, combine, inputs, nup, duplicate, paper, true_size, print_pdf, delete, show):
    """Render markdown to PDF using a LaTeX template.

    Input is a markdown FILE, literal markdown TEXT, or '-' / a pipe for stdin.
    One input renders to TEMPLATE.pdf (or -o). Several render to one NAME.pdf
    next to each NAME.md (text: text-N.pdf in the cwd; or all into -o DIR),
    or with --combine to one PDF in that order.
    """
    check_deps()
    if delete and not print_pdf:
        raise click.UsageError("--delete only makes sense with --print")
    separate = len(inputs) > 1 and not combine
    if separate and output and not output.is_dir():
        raise click.ClickException(
            f"-o {output} is not a directory; with several inputs use -o DIR or --combine"
        )

    inputs_dir = tempfile.TemporaryDirectory()
    sources = input_sources(inputs, Path(inputs_dir.name))
    template_name = resolve_template_name(template_name, sources[0].path)
    base = get_template_base()
    template_file = base / template_name / "template.tex"
    if not template_file.exists():
        available = template_names(base)
        raise click.ClickException(
            f"Template '{template_name}' not found at {template_file}\n"
            + (f"Available: {', '.join(available)}\n" if available else "")
            + f"Create it with: blemdoc template {template_name}"
        )

    ensure_common(base)
    tmpl_yml = load_template_yml(base, template_name)
    defaults = load_defaults(base, template_name)
    # flag > blemdoc.yml > none
    nup = nup or tmpl_yml.get("nup")
    duplicate = duplicate or tmpl_yml.get("duplicate", False)
    duplex = tmpl_yml.get("duplex", False)
    paper = (paper or tmpl_yml.get("paper") or "a4").lower().removesuffix("paper") + "paper"
    true_size = true_size or tmpl_yml.get("true_size", False)

    user = logged_in_user()
    history = load_history()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        base_args = list(tmpl_yml.get("pandoc_args") or [])
        if tmpl_yml.get("hrule_pagebreak"):
            lua = tmpdir / "hrule.lua"
            lua.write_text(HRULE_FILTER)
            base_args.append(f"--lua-filter={lua}")

        # Each file renders on its own so per-file frontmatter (title, date)
        # stays intact; multiple files then merge into one PDF.
        singles = []
        for i, src in enumerate(sources):
            markdown = src.path
            fm, body = split_frontmatter(markdown.read_text(encoding="utf-8"))
            fm, variables, asked = resolve_properties(
                fm, src, tmpl_yml, defaults, template_file.parent, history
            )
            if asked and src.is_file:
                add_to_frontmatter(markdown, asked)
                click.echo(f"{src.label}: saved {', '.join(asked)} to frontmatter", err=True)
            if tmpl_yml.get("auto_date") and not fm.get("date"):
                fm["date"] = date.today().isoformat()
            if user and "user" not in fm:
                fm["user"] = user
            source = tmpdir / f"doc{i}.md"
            write_markdown(fm, body, source)
            # images etc. relative to the original markdown still resolve
            extra_args = [*base_args, f"--resource-path=.:{markdown.parent}"]
            for key, value in variables.items():
                extra_args += ["-V", f"{key}={value}"]
            single = tmpdir / f"doc{i}.pdf"
            run_pandoc(source, template_file, single, extra_args)
            singles.append(single)

        if any(v is None for v in defaults.values()):
            save_history(history)

        def finish(pdf, out, counts):
            if nup:
                # front/back pairs never straddle file boundaries
                nup_pdf(
                    pdf, out, nup,
                    duplex=duplex,
                    delta=tmpl_yml.get("delta"),
                    frame=tmpl_yml.get("frame", False),
                    margin=tmpl_yml.get("margin"),
                    duplicate=duplicate,
                    pairs=duplex_pairs(counts) if duplex else None,
                    paper=paper, true_size=true_size,
                )
            else:
                shutil.copy2(pdf, out)

        if separate:
            outputs = [(output or src.out_dir) / f"{src.path.stem}.pdf" for src in sources]
            for single, out in zip(singles, outputs):
                finish(single, out, [page_count(single)])
        else:
            output = output or Path(f"{template_name}.pdf")
            if len(singles) == 1:
                combined = singles[0]
            else:
                combined = tmpdir / "combined.pdf"
                merge_pdfs(singles, combined)
            finish(combined, output, [page_count(s) for s in singles])
            outputs = [output]

    inputs_dir.cleanup()
    for out in outputs:
        click.echo(str(out.resolve()))

    if print_pdf:
        for out in outputs:
            send_to_printer(out, duplex=bool(nup and duplex))
    if show:
        subprocess.run(["open", *map(str, outputs)])
    if delete:
        # lp has copied the file into the spool, so it is safe to remove
        for out in outputs:
            out.unlink()


@blemdoc.command()
@click.argument("name")
def template(name):
    """Create a new template."""
    base = get_template_base()
    template_dir = base / name
    template_file = template_dir / "template.tex"

    if template_file.exists():
        raise click.ClickException(f"Template '{name}' already exists at {template_dir}")

    template_dir.mkdir(parents=True, exist_ok=True)
    ensure_common(base)
    template_file.write_text(DEFAULT_TEMPLATE)
    (template_dir / f"{name}.blemdoc.yml").write_text(
        DEFAULT_TEMPLATE_YML.format(name=name)
    )
    click.echo(f"Created template: {template_dir}")


def existing_template(base, name):
    if name not in template_names(base):
        raise click.ClickException(
            f"Template '{name}' not found" + (
                f". Available: {', '.join(template_names(base))}" if template_names(base) else ""
            )
        )


def echo_defaults(defaults, indent=""):
    pad = max(len(k) for k in defaults)
    for key, value in defaults.items():
        click.echo(f"{indent}{key:<{pad}}  {format_value(value)}")


@blemdoc.group()
def defaults():
    """Per-template frontmatter defaults (defaults.yml in the template dir).

    A property without default (null) is asked for when a markdown lacks it.
    """


template_option = click.option(
    "-t", "--template", "name", shell_complete=complete_template, help="Template name"
)


@defaults.command(name="list")
@template_option
def defaults_list(name):
    """Show the defaults of all templates, or of -t TEMPLATE."""
    base = get_template_base()
    if name:
        existing_template(base, name)
        d = load_defaults(base, name)
        if not d:
            click.echo(f"No defaults for '{name}'.")
            return
        echo_defaults(d)
        return
    found = False
    for name in template_names(base):
        d = load_defaults(base, name)
        if d:
            found = True
            click.echo(name)
            echo_defaults(d, indent="  ")
    if not found:
        click.echo("No defaults set.")


@defaults.command(name="get")
@click.option("-t", "--template", "name", required=True, shell_complete=complete_template, help="Template name")
@click.argument("key")
def defaults_get(name, key):
    """Print one default: blemdoc defaults get -t letter place"""
    base = get_template_base()
    existing_template(base, name)
    d = load_defaults(base, name)
    if key not in d:
        raise click.ClickException(f"No default '{key}' for '{name}'")
    click.echo(format_value(d[key]))


@defaults.command(name="set")
@click.option("-t", "--template", "name", required=True, shell_complete=complete_template, help="Template name")
@click.argument("key")
@click.argument("values", nargs=-1)
def defaults_set(name, key, values):
    """Set a default: blemdoc defaults set -t letter place Winterthur

    No VALUE = asked when missing, several VALUEs = list.
    """
    base = get_template_base()
    existing_template(base, name)
    d = load_defaults(base, name)
    d[key] = parse_values(values)
    save_defaults(base, name, d)
    click.echo(f"{key}  {format_value(d[key])}")


@blemdoc.command(name="list")
def list_templates():
    """List available templates."""
    base = get_template_base()
    templates = template_names(base)
    if not templates:
        click.echo("No templates found.")
        return
    width = shutil.get_terminal_size().columns
    pad = max(len(n) for n in templates)
    for name in templates:
        desc = load_template_yml(base, name).get("description", "")
        line = f"  {name:<{pad}}  {desc}".rstrip()
        if len(line) > width:
            line = line[: width - 1] + "…"
        click.echo(line)


if __name__ == "__main__":
    blemdoc(prog_name="blemdoc")
