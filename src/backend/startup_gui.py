"""Fenêtre Tkinter/ttk de configuration initiale du serveur TEXDOU."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from src.backend.config import WrongStartupPassword, validate_startup


def request_startup_configuration(suggested: tuple[str, str, str]) -> tuple[str, str, str, str] | None:
    """Une fenêtre unique ; None signifie une annulation normale."""
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise RuntimeError(
            "Impossible d'ouvrir Tkinter (serveur graphique indisponible). "
            "Utilisez 'python run.py --no-gui' depuis un terminal."
        ) from exc

    root.title("TEXDOU — Configuration du serveur")
    root.resizable(True, False)
    root.minsize(650, 330)
    root.geometry("760x475")
    root.columnconfigure(0, weight=1)

    env_var = tk.StringVar(value=suggested[0])
    password_var = tk.StringVar()
    upload_var = tk.StringVar(value=suggested[1])
    chroma_var = tk.StringVar(value=suggested[2])
    notice_var = tk.StringVar(value="Renseignez les quatre champs, puis démarrez le backend.")
    result: tuple[str, str, str, str] | None = None

    container = ttk.Frame(root, padding=20)
    container.grid(row=0, column=0, sticky="nsew")
    container.columnconfigure(0, weight=1)
    container.columnconfigure(1, weight=0)

    ttk.Label(container, text="Configuration de démarrage TEXDOU", font=("TkDefaultFont", 13, "bold")).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 15))

    def path_field(row: int, label: str, variable: tk.StringVar, kind: str):
        ttk.Label(container, text=label).grid(row=row, column=0, columnspan=2, sticky="w", pady=(7, 3))
        entry = ttk.Entry(container, textvariable=variable)
        entry.grid(row=row + 1, column=0, sticky="ew", padx=(0, 10))

        def choose():
            current = variable.get().strip()
            if kind == "file":
                picked = filedialog.askopenfilename(
                    parent=root, title="Choisir le fichier backend.env chiffré",
                    initialfile="backend.env",
                    filetypes=[("Tous les fichiers", "*.*")],
                )
            else:
                import os
                initialdir = current if os.path.isdir(current) else None
                picked = filedialog.askdirectory(parent=root, title=label, initialdir=initialdir, mustexist=True)
            if picked:
                variable.set(picked)

        ttk.Button(container, text="Parcourir…", command=choose, width=13).grid(row=row + 1, column=1, sticky="ew")
        return entry

    env_entry = path_field(1, "Fichier backend.env chiffré (chemin absolu)", env_var, "file")
    ttk.Label(container, text="Mot de passe de démarrage").grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 3))
    pwd_entry = ttk.Entry(container, textvariable=password_var, show="•")
    pwd_entry.grid(row=4, column=0, sticky="ew", padx=(0, 10))
    show_password = tk.BooleanVar(value=False)

    def toggle_password():
        pwd_entry.configure(show="" if show_password.get() else "•")
        eye.configure(text="Masquer" if show_password.get() else "Afficher")

    eye = ttk.Checkbutton(container, text="Afficher", variable=show_password, command=toggle_password)
    eye.grid(row=4, column=1, sticky="w")

    upload_entry = path_field(5, "UPLOAD_DIR — Dossier des documents (chemin absolu)", upload_var, "directory")
    chroma_entry = path_field(7, "CHROMA_DIR — Base vectorielle (chemin absolu)", chroma_var, "directory")

    notice = ttk.Label(container, textvariable=notice_var, foreground="#9b1c1c", wraplength=700)
    notice.grid(row=9, column=0, columnspan=2, sticky="w", pady=(12, 5))

    actions = ttk.Frame(container)
    actions.grid(row=10, column=0, columnspan=2, sticky="e", pady=(5, 0))

    def cancel():
        root.quit()

    def start():
        nonlocal result
        entries = [
            ("Fichier de configuration", env_var.get(), env_entry),
            ("UPLOAD_DIR", upload_var.get(), upload_entry),
            ("CHROMA_DIR", chroma_var.get(), chroma_entry),
        ]
        for label, value, entry in entries:
            if not value.strip():
                notice_var.set(f"{label} : renseignez un chemin absolu.")
                entry.focus_set()
                return
        if not password_var.get():
            notice_var.set("Mot de passe : saisissez le mot de passe du fichier chiffré.")
            pwd_entry.focus_set()
            return
        try:
            env, upload, chroma, _values, chroma_empty = validate_startup(
                env_var.get(), password_var.get(), upload_var.get(), chroma_var.get()
            )
        except WrongStartupPassword:
            notice_var.set("Mot de passe incorrect. Corrigez-le puis réessayez.")
            pwd_entry.focus_set()
            return
        except (ValueError, OSError) as exc:
            notice_var.set(str(exc))
            return
        if chroma_empty and not messagebox.askyesno(
            "ChromaDB vide",
            "Le répertoire ChromaDB est vide. Aucune base existante n'y a été détectée.\n\nContinuer avec ce répertoire ?",
            parent=root, default=messagebox.NO,
        ):
            notice_var.set("Sélectionnez un autre dossier ChromaDB ou confirmez le dossier vide.")
            chroma_entry.focus_set()
            return
        result = (str(env), password_var.get(), str(upload), str(chroma))
        root.quit()

    ttk.Button(actions, text="Annuler", command=cancel).pack(side="left", padx=6)
    ttk.Button(actions, text="Démarrer le backend", command=start).pack(side="left")
    root.protocol("WM_DELETE_WINDOW", cancel)
    root.bind("<Return>", lambda _event: start())
    env_entry.focus_set()
    try:
        root.mainloop()
    finally:
        password_var.set("")
        root.destroy()
    return result
