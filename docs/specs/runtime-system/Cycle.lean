import Lifecycle

namespace Runtime.Cycle
open Runtime.Poll Runtime.Lang Runtime.Project

def settled (s : Flags) := s.ended && s.began && !s.invalid

def ordered : List Callback := [⟨.finish,.original⟩,⟨.begin,.successor⟩]

theorem invalidRemains (es : List Callback) (s : Flags) (bad : s.invalid = true) :
    es.foldl stepFlags s = s := by
  induction es with
  | nil => rfl
  | cons e es ih =>
    rw [List.foldl_cons,show stepFlags s e = s by simp [stepFlags,bad],ih]

theorem noFurtherEvent (es : List Callback) :
    settled (es.foldl stepFlags ⟨true,true,false⟩) = true ↔ es = [] := by
  cases es with
  | nil => simp [settled]
  | cons e es =>
    have last : stepFlags ⟨true,true,false⟩ e = ⟨true,true,true⟩ := by simp [stepFlags]
    rw [List.foldl_cons,last,invalidRemains _ _ rfl]
    simp [settled]

theorem beginAfterEnd (es : List Callback) :
    settled (es.foldl stepFlags ⟨true,false,false⟩) = true ↔ es = [⟨.begin,.successor⟩] := by
  cases es with
  | nil => simp [settled]
  | cons e es =>
    obtain ⟨name,place⟩ := e
    simp only [List.foldl_cons,stepFlags]
    simp
    split
    · rw [noFurtherEvent]
      grind
    · rw [invalidRemains _ _ rfl]
      simp [settled]
      grind

theorem exactCycle (es : List Callback) : settled (lifecycle es) = true ↔ es = ordered := by
  cases es with
  | nil => simp [settled,lifecycle,ordered]
  | cons e es =>
    obtain ⟨name,place⟩ := e
    simp only [lifecycle,List.foldl_cons,stepFlags,ordered]
    simp
    split
    · rw [beginAfterEnd]
      grind
    · rw [invalidRemains _ _ rfl]
      simp [settled]
      grind

def Bound (w : Poll.World) (n : Nat) (k : String) (v : View) :=
  v.here = true ∧ v.location = .successor ∧ v.table = true ∧ v.same = true ∧
  v.token = k ∧ v.original = (w,n) ∧ v.entered = true ∧ v.returned = true ∧ v.armed = true

theorem currentExact (w : Poll.World) (n : Nat) (k : String) (es : List Callback) (v : View) :
    current w n k (lifecycle es) v = true ↔ Bound w n k v ∧ es = ordered := by
  rw [← exactCycle]
  simp [current,Bound,settled,and_assoc]

def Live (w : Poll.World) (n : Nat) (k : String) (r : Receipt) :=
  Bound w n k r.first ∧ Bound w n k r.last ∧ r.during = [] ∧
  r.ok = true ∧ r.active = .flag true ∧ r.complete = .flag true ∧
  r.processing = .flag false ∧ r.sent = .flag false ∧ r.clean = true

theorem rechecked (w : Poll.World) (n : Nat) (k : String) (es : List Callback) (r : Receipt) :
    read w n k es r = true ↔ es = ordered ∧ Live w n k r := by
  have cancel (xs : List Callback) : ordered ++ xs = ordered ↔ xs = [] := by simp [ordered]
  simp only [read,Bool.and_eq_true,beq_iff_eq,currentExact,Live]
  grind

def Certified (w : Poll.World) (n : Nat) (k : String) (c : Check) :=
  c.past = ordered ∧ Live w n k c.first ∧ c.between = [] ∧ Live w n k c.last ∧
  c.views.core.world = w ∧ c.views.core.label = n+1 ∧
  c.views.active = .flag true ∧ c.views.complete = .flag true ∧
  c.views.processing = .flag false ∧ SameRead c.views ∧
  localClass c.views.blocker c.views.queued c.views.moves c.views.attack ≠ .unknown ∧
  (∀ seen ∈ c.seen, seen = w) ∧
  (c.popups = ["INFORMATION_POPUPS|DONE"] ∨ c.popups = ["INFORMATION_POPUPS|DONE","---END---"])

theorem detachedExact (w : Poll.World) (n : Nat) (k : String) (c : Check) :
    accepts w n k c = true ↔ Certified w n k c := by
  have orig : ((sample c.views).world != some w) = false ↔ c.views.core.world = w := by simp [sample]
  have label : ((sample c.views).turn != some (n+1)) = false ↔ c.views.core.label = n+1 := by simp [sample]
  have cancel (xs : List Callback) : ordered ++ xs = ordered ↔ xs = [] := by simp [ordered]
  simp [accepts,rechecked,emptyPopup,goodRead,threeReads,sameReadExact,Certified]
  grind [Live,sample]

-- Each attempt below is already bound to the original journal key and
-- admitted by the owner/epoch checks. A conflict dominates a success.
def result (w : Poll.World) (n : Nat) (k : String) (c : Check) (conflict : Bool) : Probe :=
  if conflict then .mismatch else if accepts w n k c then .positive else .missing

theorem recoverRequires (w : Poll.World) (n : Nat) (k : String) (c : Check) (conflict : Bool) :
    observedNext .ready (result w n k c conflict) = .delivered ↔
      conflict = false ∧ Certified w n k c := by
  rw [← detachedExact]
  cases conflict <;> cases h : accepts w n k c <;> simp [result,h,observedNext]

theorem contradictoryRecovery (w : Poll.World) (n : Nat) (k : String) (c : Check) (rest : List Probe) :
    after .ready (result w n k c true :: rest) = .conflict := by
  exact stickyFailure .conflict rest (Or.inr rfl)

abbrev Attempt := Check × Bool × Batch

def history (w : Poll.World) (n : Nat) (k : String) (xs : List Attempt) :=
  xs.map fun x => (result w n k x.1 x.2.1,x.2.2)

theorem cycleWitness (w : Poll.World) (n : Nat) (k : String) (xs : List Attempt)
    (h : after .ready ((history w n k xs).map Prod.fst) = .delivered) :
    ∃ past c other rest, xs = past ++ (c,false,other) :: rest ∧
      (∀ x ∈ past, x.2.1 = false ∧ ¬ Certified w n k x.1) ∧ Certified w n k c := by
  induction xs with
  | nil => simp [history,after] at h
  | cons x xs ih =>
    obtain ⟨c,flag,other⟩ := x
    change after (observedNext .ready (result w n k c flag)) ((history w n k xs).map Prod.fst) = .delivered at h
    cases flag
    · by_cases yes : Certified w n k c
      · exact ⟨[],c,other,xs,rfl,by simp,yes⟩
      · have miss : observedNext .ready (result w n k c false) = .ready := by
          simp [result,detachedExact,yes,observedNext]
        rw [miss] at h
        obtain ⟨past,v,o,rest,rfl,all,ok⟩ := ih h
        refine ⟨(c,false,other)::past,v,o,rest,rfl,?_,ok⟩
        intro y mem
        rcases List.mem_cons.mp mem with rfl|m
        · exact ⟨rfl,yes⟩
        · exact all _ m
    · have bad := contradictoryRecovery w n k c ((history w n k xs).map Prod.fst)
      rw [after] at bad
      rw [bad] at h
      contradiction

theorem detachedTrace (w : Poll.World) (n : Nat) (k : String) (i : Nat) (l : Ledger)
    (xs : List Attempt) (start : l i = .detached)
    (done : run l (weave i .ready (history w n k xs)) i = .delivered) :
    ∃ c other, (c,false,other) ∈ xs ∧ Certified w n k c := by
  rw [wholeTrace i .ready l _ start] at done
  have delivered : ∀ s, asPhase s = .delivered → s = .delivered := by
    intro s
    cases s <;> simp [asPhase]
  obtain ⟨past,c,o,rest,rfl,_,yes⟩ := cycleWitness w n k xs (delivered _ done)
  exact ⟨c,o,by simp,yes⟩

end Runtime.Cycle
