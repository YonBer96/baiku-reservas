@echo off
chcp 65001 >nul
cd /d "%~dp0"
set LOG=%~dp0_push_log.txt
echo ==== ADD ==== > "%LOG%"
git add reservas/urls.py reservas/views.py reservas/tests.py reservas/templates/reservas/inicio.html reservas/templates/reservas/reserva_datos.html reservas/templates/reservas/legal.html reservas/management/commands/limpiar_datos.py >> "%LOG%" 2>&1
echo ==== COMMIT ==== >> "%LOG%"
git commit -m "Textos legales, consentimientos RGPD y borrado automatico de datos" -m "- Pagina /legal/ con aviso legal, politica de privacidad y de cookies, enlazada desde el inicio." -m "- Formulario de reserva: casilla obligatoria de privacidad y consentimiento explicito para alergias en Notas." -m "- Comando limpiar_datos: vacia notas a los 30 dias y anonimiza reservas a los 12 meses." -m "- Tests para todo lo anterior." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" -m "Claude-Session: https://claude.ai/code/session_013iP6VSxB4ccDFFnMj3tc5g" >> "%LOG%" 2>&1
echo ==== PUSH ==== >> "%LOG%"
git push origin newCalendar >> "%LOG%" 2>&1
echo ==== ESTADO ==== >> "%LOG%"
git status --short >> "%LOG%" 2>&1
git log -1 --oneline >> "%LOG%" 2>&1
echo ==== FIN ==== >> "%LOG%"
