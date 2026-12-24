import ChoiceReads

namespace Runtime.Government

def Eligible (s : Setup) (target : String) (idx hash : Int) (noop : Bool) : Prop :=
  s.busy = some false ∧ s.named = some target ∧ s.index = some idx ∧ s.hash = some hash ∧
  0 ≤ idx ∧ s.canAcknowledge ∧ s.considered ≠ none ∧ s.active = some true ∧
  s.strategic = some true ∧ ∃ cur, s.current = some cur ∧
    ((noop = true ∧ cur = idx) ∨
     (noop = false ∧ cur ≠ idx ∧ s.unlocked = some true ∧ s.canChange = some true ∧
      s.made = some false ∧ (cur = -1 ∨ s.civic = some true) ∧ s.anarchy = some false ∧
      s.canRequest ∧ ∃ t turn, s.duration = some t ∧ s.turn = some turn ∧ 0 ≤ t ∧
        0 ≤ turn ∧ t + turn ≤ 9007199254740991 ∧
        (t > 0 → s.previousEnd ≠ none)))

theorem governmentPreflight (s : Setup) (target : String) (idx hash : Int) (noop : Bool) :
    preflight s target = some (idx,hash,noop) ↔ Eligible s target idx hash noop := by
  cases idxRead : s.index with
  | none => simp [preflight,Eligible,idxRead,guard]
  | some j =>
    cases hashRead : s.hash with
    | none => simp [preflight,Eligible,idxRead,hashRead,guard]
    | some h =>
      cases curRead : s.current with
      | none => simp [preflight,Eligible,idxRead,hashRead,curRead,guard]
      | some cur =>
        by_cases equal : cur = j
        · simp [preflight,Eligible,idxRead,hashRead,curRead,equal,guard,Option.bind_eq_some_iff,Option.isSome_iff_ne_none]
          grind
        · cases turns : s.duration <;> cases turn : s.turn <;>
            simp [preflight,Eligible,idxRead,hashRead,curRead,equal,turns,guard,Option.bind_eq_some_iff,Option.isSome_iff_ne_none] <;> grind

theorem nativeEffects (s : Setup) (target : String) (sameToken returned : Bool) (hash : Int) :
    (Effect.change hash ∈ effects s target sameToken returned ↔
      sameToken = false ∧ ∃ idx, Eligible s target idx hash false) ∧
    (Effect.consider ∈ effects s target sameToken returned ↔
      sameToken = false ∧ ∃ idx h noop, Eligible s target idx h noop ∧ (noop ∨ returned)) ∧
    (effects s target sameToken returned).Nodup := by
  simp only [← governmentPreflight]
  unfold effects
  cases eq : preflight s target with
  | none => simp
  | some p =>
    obtain ⟨idx,h,noop⟩ := p
    cases noop <;> cases sameToken <;> cases returned <;> simp [eq_comm]

def BoundTarget (x : Facts) := x.found ∧ x.name = x.request ∧ x.index = x.target ∧
  x.hash = x.submittedHash ∧ 0 ≤ x.target

def Considered (x : Facts) := x.entered ∧ x.returned ∧ x.ok ∧ x.considered

def Effective (s : String) := s = "GOVERNMENT_CHANGED" ∨ s = "GOVERNMENT_UNCHANGED"

theorem effectiveExact (x : Facts) :
    (∃ label, readback x = some label ∧ Effective label) ↔
    BoundTarget x ∧ x.current = x.target ∧ x.first = some false ∧ Considered x := by
  unfold readback
  split
  · simp_all [BoundTarget] <;> grind
  split
  · split <;> cases h : x.noop <;> simp_all [Effective,Considered,acknowledged,BoundTarget] <;> grind
  · split <;> simp_all [Effective] <;> grind

theorem startedExact (x : Facts) :
    readback x = some "GOVERNMENT_CHANGE_STARTED" ↔ BoundTarget x ∧
    (x.current ≠ x.target ∨ x.first ≠ some false) ∧ x.noop = false ∧ x.accepted ∧
    x.duration > 0 ∧ x.second = some true ∧ x.made ∧
    x.ending = x.turn + x.duration ∧ x.ending ≠ x.prior ∧ Considered x := by
  unfold readback
  split
  · simp_all [BoundTarget] <;> grind
  split
  · split <;> cases h : x.noop <;> simp_all <;> grind
  · split <;> simp_all [acknowledged,Considered,BoundTarget] <;> grind

theorem confirmedEffective (x : Facts) :
    (readback x).map status = some "confirmed" ↔
    BoundTarget x ∧ x.current = x.target ∧ x.first = some false ∧ Considered x := by
  rw [← effectiveExact]
  unfold readback
  split
  · simp
  split
  · split <;> cases x.noop <;> simp [status,Effective]
  · split <;> simp [status,Effective]

theorem transitionExact (x : Facts) :
    (readback x).map status = some "started" ↔ readback x = some "GOVERNMENT_CHANGE_STARTED" := by
  cases h : readback x with
  | none => simp
  | some s => simp [status]

theorem observedStatusExact :
    ∀ r ∈ observed, status r.2.2.1 = r.2.2.2 ∧
      (r.2.2.2 = "confirmed" ↔ r.2.1 = r.1) := by
  simp [observed,status]

theorem transitionWitness :
    ∃ x : Facts, (readback x).map status = some "started" ∧ x.current ≠ x.target ∧
      (x.target,x.current,"GOVERNMENT_CHANGE_STARTED","started") ∈ observed := by
  refine ⟨⟨true,"GOVERNMENT_OLIGARCHY","GOVERNMENT_OLIGARCHY",2,402,402,
    -1,2,none,some true,false,true,true,41,3,44,-1,true,true,true,true⟩,?_⟩
  decide

end Runtime.Government
