-- Generated from end_turn.py and Lua turn_readiness.py.
import Language
namespace Runtime.Lang

def fact (v : V) : V :=
  let r := pcall v
  (either .lua (both .lua (both .lua r.1 (flagType r.2)) (either .lua (both .lua r.2 (.text "1")) (.text "0"))) (.text "?"))

def luaReason (blocker queued moves attack : Option Bool) : V :=
  (either .lua (both .lua (tri blocker) (.text "BLOCKED")) (either .lua (both .lua (tri queued) (.text "QUEUED_MOVE_CURRENT")) (either .lua (both .lua (tri moves) (.text "UNITS_HAVE_MOVES")) (either .lua (both .lua (tri attack) (.text "CITY_RANGE_ATTACK")) (either .lua (both .lua (either .lua (same (tri blocker) .absent) (either .lua (same (tri queued) .absent) (either .lua (same (tri moves) .absent) (same (tri attack) .absent)))) (.text "READINESS_UNKNOWN")) (.text "NONE"))))))

def pyReason (blocker queued moves attack : Option Bool) : V :=
  (choose .py (same (tri blocker) (.flag true)) (.text "BLOCKED") (choose .py (same (tri queued) (.flag true)) (.text "QUEUED_MOVE_CURRENT") (choose .py (same (tri moves) (.flag true)) (.text "UNITS_HAVE_MOVES") (choose .py (same (tri attack) (.flag true)) (.text "CITY_RANGE_ATTACK") (choose .py (either .py (same .absent (tri blocker)) (either .py (same .absent (tri queued)) (either .py (same .absent (tri moves)) (same .absent (tri attack))))) (.text "READINESS_UNKNOWN") (.text "NONE"))))))

inductive Local where | missing | unknown | clear | blocked deriving DecidableEq
def localValue (r : Local) : V := if r == .missing then .absent else .collection false
def reasonValue : Local → V
  | .missing => .failed
  | .unknown => .text "READINESS_UNKNOWN"
  | .clear => .text "NONE"
  | .blocked => .text "BLOCKED"

def pyReady (a c p : Option Bool) (errors : Bool) (reason : Local) : V :=
  (choose .py (either .py (either .py (same (.flag false) (tri a)) (same (.flag false) (tri c))) (same (tri p) (.flag true))) (.flag false) (choose .py (either .py (.collection (!errors)) (both .py (localValue reason) (same (reasonValue reason) (.text "READINESS_UNKNOWN")))) .absent (choose .py (both .py (both .py (same (.flag true) (tri a)) (same (.flag true) (tri c))) (same (tri p) (.flag false))) (.flag true) .absent)))

def pyPhase (a c p : Option Bool) (errors : Bool) (reason : Local) : V :=
  (choose .py (either .py (.collection (!errors)) (both .py (localValue reason) (same (reasonValue reason) (.text "READINESS_UNKNOWN")))) (.text "UNKNOWN") (choose .py (same (tri a) (.flag false)) (.text "WAITING_FOR_PLAYERS") (choose .py (both .py (same (tri a) (.flag true)) (same (tri c) (.flag false))) (.text "LOCAL_TURN_STARTING") (choose .py (both .py (same (tri a) (.flag true)) (same (tri c) (.flag true))) (choose .py (same (tri p) (.flag true)) (.text "UI_PROCESSING") (choose .py (same (tri p) (.flag false)) (choose .py (both .py (localValue reason) (.flag (reason == .blocked))) (.text "LOCAL_ACTION_REQUIRED") (.text "LOCAL_READY")) (.text "UNKNOWN"))) (.text "UNKNOWN")))))

def later (before : Nat) : Option Nat → V
  | none => .failed
  | some n => .flag (decide (n > before))

def pyAdvance (before : Nat) (after : Option Nat) (ready : V) (sameWorld : Bool) : V :=
  (both .py (.flag after.isSome) (both .py (later before after) (both .py (same ready (.flag true)) (.flag sameWorld))))

def readBoolean (values : Option (List V)) : V :=
  let r := match values with
    | none => (V.flag false, V.text "error")
    | some xs => (V.flag true, xs.headD .absent)
  choose .lua (both .lua r.1 (flagType r.2)) r.2 .absent

def turnBoth (a b : V) : V :=
  choose .lua (either .lua (same a (.flag false)) (same b (.flag false))) (.flag false)
    (choose .lua (both .lua (same a (.flag true)) (same b (.flag true))) (.flag true) .absent)

def pyAll (a b c : Option Bool) : V :=
  (choose .py (either .py (same (.flag false) (tri a)) (either .py (same (.flag false) (tri b)) (same (.flag false) (tri c)))) (.flag false) (choose .py (either .py (same .absent (tri a)) (either .py (same .absent (tri b)) (same .absent (tri c)))) .absent (.flag true)))

structure Tactical where
  auto_end_turn : Option Bool
  city_range_turn_blocking : Option Bool
  allow_tactical_commands : Option Bool
  first_ready_unit_present : Option Bool
  city_range_notification : Option Bool

def luaMoves (f : Tactical) := (turnBoth (turnBoth (tri f.auto_end_turn) (tri f.allow_tactical_commands)) (tri f.first_ready_unit_present))
def luaAttack (f : Tactical) := (turnBoth (turnBoth (tri f.city_range_turn_blocking) (tri f.allow_tactical_commands)) (tri f.city_range_notification))
def summariesOK (f : Tactical) (moves attack : Option Bool) :=
  !((tri moves != pyAll f.auto_end_turn f.allow_tactical_commands f.first_ready_unit_present) || (tri attack != pyAll f.city_range_turn_blocking f.allow_tactical_commands f.city_range_notification))

end Runtime.Lang
