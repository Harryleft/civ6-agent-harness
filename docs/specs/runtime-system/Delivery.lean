import Writes

namespace Runtime.Delivery
open Runtime.Journal

theorem insertExact (key epoch : Nat) (session tool encoded : String) (client : Option String) :
    let r := record key epoch session tool encoded client
    r.id = key ∧ r.epoch = epoch ∧ r.state = .recorded ∧ r.batch = none ∧ r.reason = none ∧
    r.session = session ∧ r.tool = tool ∧ r.arguments = encoded ∧ r.client = client ∧
    r.action = none ∧ r.confirmations = none ∧ r.roster = none ∧ r.results = none ∧ r.native = none := by
  simp [record]

theorem bindActionExact (r q : Row) (key epoch : Nat) (rid : String) :
    bindAction r key epoch rid = some q ↔ r.id = key ∧ r.epoch = epoch ∧ r.action = none ∧
      r.batch = none ∧ q = { r with action := some rid } := by
  simp [bindAction]
  grind

theorem advanceRowExact (r q : Row) (epoch : Nat) (prior next : Stage) :
    advance r epoch prior next = some q ↔ r.batch = none ∧ r.epoch = epoch ∧
      r.state = prior ∧ q = { r with state := next } := by
  simp [advance]
  grind

theorem removeExact (r : Row) (epoch : Nat) (zero : Bool) :
    remove r epoch zero = true ↔ r.batch = none ∧ r.epoch = epoch ∧
      (r.state = .recorded ∨ (r.state = .submitting ∧ zero)) := by
  simp [remove]
  grind

-- Declarative postcondition, including columns that must be preserved.
def Change (c : Batch) (r : Row) (out : Option Row) : Prop :=
  r.batch = none ∧
  ((r.state = .recorded ∧ r.epoch = c.epoch ∧ c.discard = some r.id ∧ r.id = c.key ∧ out = none) ∨
   (r.state = .unknown ∧ c.reason ≠ none ∧ r.id ≠ c.key ∧
     out = some { r with state := .retired, batch := some c.key, reason := c.reason }) ∨
   ((r.id = c.key ∨ c.reason = none) ∧
     ((r.state = .submitting ∧ r.epoch = c.epoch) ∨ (r.state = .unknown ∧ (c.probe ∨ r.epoch = c.epoch))) ∧
     out = some { r with state := .settled, batch := some c.key }))

theorem writeExact (c : Batch) (r : Row) (out : Option Row) :
    write c r = some out ↔ Change c r out := by
  cases h : c.reason <;> simp [Change,write,remove,h]
  all_goals grind (splits := 30)

-- Only selected primary keys are visited. The caller obtains these in id
-- order from _read after validating them, holding the controller lease.
def applyRows (c : Batch) (selected : Nat → Bool) : List Row → Option (List Row)
  | [] => some []
  | r :: rs => do
    let head ← if selected r.id then write c r else some (some r)
    let tail ← applyRows c selected rs
    return head.toList ++ tail

inductive Changes (c : Batch) (selected : Nat → Bool) : List Row → List Row → Prop where
  | nil : Changes c selected [] []
  | keep {r rs tail} : selected r.id = false → Changes c selected rs tail →
      Changes c selected (r :: rs) (r :: tail)
  | edit {r out rs tail} : selected r.id → Change c r out → Changes c selected rs tail →
      Changes c selected (r :: rs) (out.toList ++ tail)

theorem batchWrites (c : Batch) (selected : Nat → Bool) (rs after : List Row) :
    applyRows c selected rs = some after ↔ Changes c selected rs after := by
  constructor
  · induction rs generalizing after with
    | nil => simp [applyRows]; rintro rfl; exact .nil
    | cons r rs ih =>
      cases sel : selected r.id with
      | false =>
        cases h : applyRows c selected rs <;> simp [applyRows,sel,h]
        rintro rfl
        exact .keep sel (ih _ h)
      | true =>
        cases h : write c r <;> cases k : applyRows c selected rs <;> simp [applyRows,sel,h,k]
        rintro rfl
        exact .edit sel ((writeExact ..).mp h) (ih _ k)
  · intro h
    induction h with
    | nil => rfl
    | keep no _ ih => simp [applyRows,no,ih]
    | edit yes change _ ih => simp [applyRows,yes,(writeExact ..).mpr change,ih]

-- Receipt stores the pre-update requests even if the last row is unsent.
-- Encoded SQL cells are compared before decoding. _request does not
-- include the native witness or the batch metadata in the wire request.
structure Original where
  id : Nat
  epoch : Nat
  state : Stage
  session : String
  tool : String
  arguments : String
  client : Option String
  action : Option String
  confirmations : Option String
  roster : Option String
  results : Option String

def snapshot (r : Row) : Original :=
  ⟨r.id,r.epoch,r.state,r.session,r.tool,r.arguments,r.client,r.action,r.confirmations,r.roster,r.results⟩

structure Receipt where
  id : Nat
  tool : String
  result : String
  outcome : Option Runtime.Data.Value
  originals : List Original
  reason : Option String

structure DB where
  rows : List Row
  delivery : Nat → Option Receipt
  archive : Nat → Option Receipt

def store (d : DB) (after : List Row) (v : Receipt) : DB :=
  ⟨after,fun n => if n = v.id then some v else d.delivery n,
   fun n => if n = v.id ∧ v.reason ≠ none then some v else d.archive n⟩

-- The validation of the recovery flag, skip evidence, JSON encoding,
-- and statement or commit failures are explicit inputs to the transaction.
structure Call where
  batch : Batch
  selected : Nat → Bool
  expected : Nat
  tool : String
  result : String
  outcome : Option Runtime.Data.Value
  recoveryOK : Bool
  skipOK : Bool
  committed : Bool

def originals (x : Call) (d : DB) := d.rows.filter (fun r => r.batch.isNone && x.selected r.id)

def receipt (x : Call) (d : DB) : Receipt :=
  ⟨x.batch.key,x.tool,x.result,x.outcome,(originals x d).map snapshot,x.batch.reason⟩

def transaction (x : Call) (d : DB) : DB × Bool :=
  let c := x.batch
  let rs := originals x d
  if rs.isEmpty || rs.length != x.expected || rs.getLast?.map (·.id) != some c.key ||
    (c.reason.isSome && !x.recoveryOK) then (d,false)
  else match applyRows c (fun n => rs.any fun r => r.id == n) d.rows with
    | none => (d,false)
    | some after =>
      if !x.skipOK || (d.delivery c.key).isSome || (c.reason.isSome && (d.archive c.key).isSome)
        || !x.committed then (d,false)
      else (store d after (receipt x d),true)

def Authorized (x : Call) (d : DB) (after : List Row) : Prop :=
  let c := x.batch
  let rs := originals x d
  rs ≠ [] ∧ rs.length = x.expected ∧ rs.getLast?.map (·.id) = some c.key ∧
    (c.reason ≠ none → x.recoveryOK ∧ d.archive c.key = none) ∧
    Changes c (fun n => rs.any fun r => r.id == n) d.rows after ∧
    x.skipOK ∧ d.delivery c.key = none ∧ x.committed

theorem deliveryAtomic (x : Call) (d : DB) :
    (∀ out, transaction x d = (out,true) ↔
      ∃ after, Authorized x d after ∧ out = store d after (receipt x d)) ∧
    ((transaction x d).2 = false → (transaction x d).1 = d) := by
  simp only [Authorized,← batchWrites,transaction]
  split
  · simp_all <;> grind
  · split
    · simp_all
    · split <;> simp_all [Option.isSome_iff_ne_none] <;> grind

theorem otherKeys (x : Call) (d : DB) (n : Nat) (other : n ≠ x.batch.key) :
    (transaction x d).1.delivery n = d.delivery n ∧
    (transaction x d).1.archive n = d.archive n := by
  simp only [transaction]
  split
  · simp
  · split
    · simp
    · split <;> simp [store,receipt,other]

theorem confirmationWrites (x : Runtime.Finalize.Facts) (b : Batch) (r : Row)
    (newest : b.key = r.id) (active : r.batch = none) (localRow : r.epoch = b.epoch)
    (unsent : r.state = .recorded) (drop : b.discard = some r.id)
    (fresh : x.current) (free : x.owned = false) (ordinary : x.recovery = false)
    (entry : x.entered = false) (token : x.client) (overlap : x.overlap)
    (terminal : x.confirmed ∨ x.started) :
    Runtime.Finalize.plan x = .include ∧ write b r = some none := by
  have no : Runtime.Finalize.plan x ≠ .retire := by simp [Runtime.Finalize.retireExact,ordinary]
  exact ⟨(Runtime.Finalize.includeExact x fresh no).mpr
    ⟨free,Or.inl ⟨entry,token,overlap,terminal⟩⟩,(writeExact ..).mpr
    ⟨active,Or.inl ⟨unsent,localRow,drop,newest.symm,rfl⟩⟩⟩

theorem originalInReceipt (x : Call) (d : DB) (r : Row) (present : r ∈ d.rows)
    (active : r.batch = none) (chosen : x.selected r.id)
    (done : (transaction x d).2 = true) :
    ∃ v, (transaction x d).1.delivery x.batch.key = some v ∧
      snapshot r ∈ v.originals ∧ v.outcome = x.outcome ∧ v.result = x.result := by
  have h : transaction x d = ((transaction x d).1,true) := by rw [← done]
  obtain ⟨after,_,effect⟩ := ((deliveryAtomic x d).1 _).mp h
  rw [effect]
  refine ⟨receipt x d,by simp [store,receipt],?_,rfl,rfl⟩
  exact List.mem_map.mpr ⟨r,List.mem_filter.mpr ⟨present,by simp [active,chosen]⟩,rfl⟩

end Runtime.Delivery
