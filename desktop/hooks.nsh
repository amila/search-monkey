; The Python of the version before goes whole, so that nothing of it is taken for a part of the new one.
!macro NSIS_HOOK_PREINSTALL
  RMDir /r "$INSTDIR\python"
!macroend
