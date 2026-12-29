# Shell Completion

This page explains how to complete the options of `cja_auto_sdr` with the Tab key in Bash, Zsh and Fish. PowerShell is not supported.

## 1. Install argcomplete

Completion needs the `completion` extra, and the command `register-python-argcomplete` must be on your `PATH`.

```bash
# Installed with uv tool
uv tool install "cja-auto-sdr[completion]" --with-executables-from argcomplete

# Installed with pip
pip install "cja-auto-sdr[completion]"
```

With `uv tool install`, the second part of the command is necessary. Without it, uv does not add `register-python-argcomplete` to your `PATH`.

## 2. Turn It On

Add the line that `--completion` prints to the start file of your shell:

```bash
# Bash
cja_auto_sdr --completion bash >> ~/.bashrc

# Zsh
cja_auto_sdr --completion zsh >> ~/.zshrc

# Fish
mkdir -p ~/.config/fish/completions
cja_auto_sdr --completion fish > ~/.config/fish/completions/cja_auto_sdr.fish
```

Run this once, and then open a new terminal.

In a virtual environment, do not add the line to the start file, because the environment is not active yet when the shell starts. Run this after you activate the environment:

```bash
eval "$(cja_auto_sdr --completion bash)"
```

In Zsh, write `zsh` in place of `bash`.

## 3. Test It

Type the start of an option and press Tab:

- `cja_auto_sdr --list-` shows all options that start with `--list-`.
- `cja_auto_sdr dv_12345 --format ` shows the formats.

Data view names and IDs are not completed, because the tool would need to ask Adobe for them.

## If Nothing Happens

1. Run `register-python-argcomplete cja_auto_sdr`. If the shell does not find the command, repeat step 1.
2. Check that the start file has the line, e.g., with `grep argcomplete ~/.zshrc`.
