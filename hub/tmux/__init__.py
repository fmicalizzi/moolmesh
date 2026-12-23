"""tmux observer: read-only view of the tmux sessions of this machine and of
remote hosts reached over SSH, with a short LLM phrase and a traffic light per
pane (state in ``~/.moolmesh/tmux.db``, never in events.db / workspace.db /
github.db).

Read-only: nothing here sends keys to a pane or writes into one.
"""
