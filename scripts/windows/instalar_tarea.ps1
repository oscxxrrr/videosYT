# Crea la tarea diaria "Short diario (PC)" en el Programador de tareas de Windows.
# Ejecútalo UNA vez: clic derecho → "Ejecutar con PowerShell" (o en PowerShell: .\instalar_tarea.ps1)
# Para cambiar la hora: edita $Hora y vuelve a ejecutarlo. Para quitarla:
#   Unregister-ScheduledTask -TaskName "Short diario (PC)" -Confirm:$false
$Hora   = "15:00"
$Distro = "Ubuntu"
$Script = "/home/oscar/proyectos/videosYT/scripts/run_pc.sh"

$action   = New-ScheduledTaskAction -Execute "wsl.exe" -Argument "-d $Distro -u oscar -- bash $Script"
$trigger  = New-ScheduledTaskTrigger -Daily -At $Hora
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 5)
Register-ScheduledTask -TaskName "Short diario (PC)" -Action $action -Trigger $trigger -Settings $settings `
            -Description "Genera el Short con ComfyUI y lo sube (videosYT)" -Force | Out-Null
Write-Host "Tarea creada: todos los días a las $Hora (se sube a las 17:30; si el PC estaba apagado, en cuanto lo enciendas antes de las 17:00)."
