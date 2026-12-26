import Units
import Ingress

namespace Runtime.Snapshot
open Runtime.Data Runtime.Ingress Runtime.Effects Runtime.Signals

-- Successful _request results ordered by SQL primary key. Inactive
-- entries only participate in the WHERE test. 'action' is normalized.
structure Record where
  key : Nat
  retiredBy : Option Nat
  session : String
  epoch : Nat
  state : RowState
  token : Option String
  client : Option String
  confirmations : Option (List String)
  tool : String
  action : String

-- The outer Option distinguishes no witness from a stored invalid JSON
-- document. The inner one supplies the same pre-hook tree as Ingress.
abbrev Native := Nat → Option (Option Value)

structure Database where
  ordered : List Record
  receipt : Option Nat
  schema : Bool
  native : Native
  badRows : Bool
  badDelivery : Bool
  badSchema : Bool
  badJoin : Bool

structure Timeline where
  first : Database
  afterRows : Database
  afterDelivery : Database
  afterSchema : Database

inductive Access where | observer | controller | nested
inductive Op where | begin | requests | delivery | schema | join

structure View where
  rows : List Record := []
  receipt : Option Nat := none
  witness : Native := fun _ => none
  failed : Bool := false

structure Machine where
  transaction : Bool
  pinned : Option Database
  present : Bool := false
  view : View := {}

-- SQL interface semantics: BEGIN defers snapshot acquisition to the
-- first SELECT. In a nested call first denotes the caller's version.
-- Between SELECTs the committed database can change arbitrarily.
def initial (mode : Access) (t : Timeline) : Machine :=
  match mode with
  | .nested => {transaction := true, pinned := some t.first}
  | _ => {transaction := false, pinned := none}

def execute (joins : Record → Nat → Bool) (t : Timeline) (s : Machine) (op : Op) : Machine :=
  if s.view.failed then s else
  match op with
  | .begin => {s with transaction := true}
  | .requests =>
    let db := s.pinned.getD t.first
    {s with pinned := if s.transaction then some db else none,
            view := {s.view with rows := db.ordered.filter (·.retiredBy.isNone), failed := db.badRows}}
  | .delivery =>
    let db := s.pinned.getD t.afterRows
    {s with view := {s.view with receipt := db.receipt, failed := db.badDelivery}}
  | .schema =>
    if s.view.rows.isEmpty || s.view.receipt.isSome then s else
    let db := s.pinned.getD t.afterDelivery
    {s with present := db.schema, view := {s.view with failed := db.badSchema}}
  | .join =>
    if !s.present then s else
    let db := s.pinned.getD t.afterSchema
    let fetch := fun n => if db.ordered.any (fun r => joins r n) then db.native n else none
    {s with view := {s.view with witness := fetch, failed := db.badJoin}}

structure Owner where
  kind : String
  key : Option Nat
  token : Option String

structure Update where
  state : RowState
  client : Option String
  confirmations : Option (List String)
  command : Option String

structure Memory where
  session : String
  epoch : Option Nat
  live : Nat → Bool
  pending : List Bool
  owners : List Owner

def hotseat (tool : String) : Option String :=
  if tool == "begin_hotseat_turn" then some "hotseat begin"
  else if tool == "end_hotseat_turn" then some "hotseat end" else none

def facts (m : Memory) (r : Record) : Row :=
  ⟨r.state, some r.epoch != m.epoch, m.live r.key, r.tool == "skip_remaining_units"⟩

def project (v : View) (m : Memory) (r : Record) : Candidate :=
  let w := ((v.witness r.key).bind parse).getD Value.null
  let token := stringKey (w.field "request_id")
  ⟨r.key, facts m r, r.tool, r.action, w.isObject,
   !defaultFalse w "scope_invalid", !defaultFalse w "probe_open",
   token.any hex32, token == r.token⟩

def supported (c : Candidate) :=
  ["purchase_tile","purchase_item","end_turn","city_attack"].contains c.tool ||
    (c.tool == "unit_action" && recoverableUnitActions.contains c.action)

inductive Choice where | skip | fault | found (c : Candidate)

def scanRows (f : Record → Choice) : List Record → Choice
  | [] => .skip
  | r :: rs => match f r with
    | .skip => scanRows f rs
    | other => other

-- The fields projected here are the recovery branch, detached keys,
-- optional probe key and the updates to each pending owner, in order.
-- [] on failure means that no enrichment has been applied.
structure Report where
  recovery : Recovery
  probe : Option Nat
  updates : List (Option Update)

def failure : Report := ⟨.unavailable, none, []⟩

end Runtime.Snapshot
