# Activar monitor com systemd de utilizador

Ajuste `WorkingDirectory`/`ExecStart` se instalar noutra pasta.

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/legislacao-monitor.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now legislacao-monitor.service
systemctl --user status legislacao-monitor.service
journalctl --user -u legislacao-monitor.service -f
```

Para desactivar: `systemctl --user disable --now legislacao-monitor.service`.
