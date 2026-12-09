FUNCTION_BLOCK FB_DemoBatch
VAR_INPUT
    xStart : BOOL;
    xReset : BOOL;
    xPermissive : BOOL;
    xProcessDataValid : BOOL;
    xSimulatedStepComplete : BOOL;
END_VAR
VAR_OUTPUT
    eState : E_DemoBatchState := DemoIdle;
    xBusy : BOOL;
    xDone : BOOL;
    xInterrupted : BOOL;
END_VAR
VAR
    xStartArmed : BOOL;
    xStartEdge : BOOL;
END_VAR

(* Require an observed low after initialization before accepting a start. *)
xStartEdge := xStart AND xStartArmed;
xStartArmed := NOT xStart;

CASE eState OF
    DemoIdle:
        IF xStartEdge AND xPermissive AND xProcessDataValid
           AND NOT xSimulatedStepComplete AND NOT xReset THEN
            eState := DemoRunning;
        END_IF;

    DemoRunning:
        IF xReset OR NOT xPermissive OR NOT xProcessDataValid THEN
            eState := DemoInterrupted;
        ELSIF xSimulatedStepComplete THEN
            eState := DemoComplete;
        END_IF;

    DemoComplete, DemoInterrupted:
        IF xReset AND NOT xStart THEN
            eState := DemoIdle;
        END_IF;

ELSE
    eState := DemoInterrupted;
END_CASE;

(* Publish once from the state reached in this scan. *)
xBusy := eState = DemoRunning;
xDone := eState = DemoComplete;
xInterrupted := eState = DemoInterrupted;
END_FUNCTION_BLOCK
