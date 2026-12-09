FUNCTION_BLOCK FB_AbbDriveTelemetry
VAR_INPUT
    xRxValid : BOOL;
END_VAR
VAR_IN_OUT
    DriveData : DrvDataType;
END_VAR
VAR_OUTPUT
    wStatusWord : WORD;
    iActual1Raw : INT;
    iActual2Raw : INT;
    wRxValid : WORD;
END_VAR

(* Run after the ABB communication FB. xRxValid comes from project diagnostics. *)
wStatusWord := DriveData.wStatusWord;
iActual1Raw := DriveData.iActValue1;
iActual2Raw := DriveData.iActValue2;

IF xRxValid THEN
    wRxValid := WORD#1;
ELSE
    wRxValid := WORD#0;
END_IF;
END_FUNCTION_BLOCK
