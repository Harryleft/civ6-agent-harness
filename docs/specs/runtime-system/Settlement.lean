import Counts

namespace Runtime.Settlement
open Runtime.Journal Runtime.Data

theorem countsExact (a b c total n p : Nat) :
    reject a b c total n p = false ↔
    a = 1 ∧ b = n ∧ c = p ∧ total = 1 + n + p := by
  simp [reject,and_assoc]

-- Each entry in a LEFT JOIN contributes max(1, matches) to count(*)
-- and matches to count(n.id). Here native IDs have been checked non-null.
def joinCounts (native : List Nat) : List Nat → Nat × Nat
  | [] => (0,0)
  | k :: ks =>
    let c := native.count k
    let rest := joinCounts native ks
    (max 1 c + rest.1, c + rest.2)

theorem leftCountExact (native ids : List Nat) (u : native.Nodup) :
    joinCounts native ids = (ids.length, (ids.filter native.contains).length) := by
  induction ids with
  | nil => rfl
  | cons k ks ih =>
    by_cases mem : k ∈ native <;> simp [joinCounts,ih,u.count,mem,Nat.add_comm]

theorem inSubquery (native ids : List Nat) (u : native.Nodup) (v : ids.Nodup) :
    joinCounts native ids = (ids.length, (native.filter ids.contains).length) := by
  rw [leftCountExact _ _ u]
  have perm : (ids.filter native.contains).Perm (native.filter ids.contains) := by
    apply (List.perm_ext_iff_of_nodup (v.sublist List.filter_sublist)
      (u.sublist List.filter_sublist)).mpr
    simp [and_comm]
  rw [perm.length_eq]

-- IDs determine deletion only. Every non-key column is retained verbatim.
structure Tables where
  disk : Disk
  archive : List (Nat × String)
  pendingText : Nat → Option String
  witnessText : Nat → Option String

def matchesBatch (n : Nat) (r : Stored) := r.state == .settled && r.batch == some n
def keys (d : Disk) (n : Nat) := (d.rows.filter (matchesBatch n)).map Stored.id

def erase (f : Nat → Option α) (p : Nat → Bool) := fun k => if p k then none else f k

def target (t : Tables) (n : Nat) : Tables :=
  let d := t.disk
  let ids := keys d n
  { t with disk := { d with queue := d.queue.tail, payload := erase d.payload (· == n),
                             rows := d.rows.filter (fun r => !matchesBatch n r),
                             witness := d.witness.filter (fun k => !ids.contains k) },
           pendingText := erase t.pendingText ids.contains,
           witnessText := erase t.witnessText (fun k => d.witness.contains k && ids.contains k) }

-- A DELETE can miss a subset of its targets (e.g. RAISE(IGNORE)).
-- Extra counted writes or a statement/commit failure force atomic rollback.
structure Fault where
  delivery : Nat → Bool
  native : Nat → Bool
  pending : Nat → Bool
  extra : Nat
  abort : Bool

def cleaned (t : Tables) (deliver nat pend : Nat → Bool) : Tables :=
  let d := t.disk
  { t with disk := { d with queue := d.queue.filter (fun k => !deliver k),
                             payload := erase d.payload deliver,
                             rows := d.rows.filter (fun r => !pend r.id),
                             witness := d.witness.filter (fun k => !nat k) },
           pendingText := erase t.pendingText pend,
           witnessText := erase t.witnessText nat }

def affected (ks : List Nat) (ok : Nat → Bool) := ks.filter ok

def tx (t : Tables) (n : Nat) (f : Fault) : Tables × Bool :=
  let d := t.disk
  let pre := joinCounts d.witness (keys d n)
  let sub := (d.rows.filter fun r => (sqlCleanup (r.state == .settled) (r.batch == some n)).1).map Stored.id
  let del := affected (d.queue.filter (· == n)) f.delivery
  let nat := affected (d.witness.filter sub.contains) f.native
  let pend := affected ((d.rows.filter fun r => (sqlCleanup (r.state == .settled) (r.batch == some n)).2).map Stored.id) f.pending
  if f.abort || reject del.length nat.length pend.length
      (del.length + nat.length + pend.length + f.extra) pre.2 pre.1 then (t,false)
  else (cleaned t del.contains nat.contains pend.contains,true)

theorem affectedExact (ks : List Nat) (ok : Nat → Bool) :
    (affected ks ok).length = ks.length ↔ affected ks ok = ks :=
  ⟨List.Sublist.eq_of_length List.filter_sublist,fun h => congrArg List.length h⟩

def Unique (t : Tables) := t.disk.queue.Nodup ∧ (t.disk.rows.map Stored.id).Nodup ∧ t.disk.witness.Nodup

def Complete (t : Tables) (n : Nat) (f : Fault) : Prop :=
  f.abort = false ∧ f.extra = 0 ∧ f.delivery n = true ∧
  (∀ k ∈ keys t.disk n, f.pending k = true) ∧
  (∀ k ∈ t.disk.witness, k ∈ keys t.disk n → f.native k = true)

theorem keySet (d : Disk) (n : Nat) (uniq : (d.rows.map Stored.id).Nodup) :
    (keys d n).Nodup ∧ ∀ r ∈ d.rows, (keys d n).contains r.id = matchesBatch n r := by
  refine ⟨uniq.sublist (List.filter_sublist.map _),?_⟩
  intro r hr
  rw [Bool.eq_iff_iff,List.contains_iff_mem,keys,List.mem_map]
  constructor
  · rintro ⟨x,h,e⟩
    obtain ⟨hx,h⟩ := List.mem_filter.mp h
    have inj : ∀ a ∈ d.rows, ∀ b ∈ d.rows, a.id = b.id → a = b := by
      have pairs := List.pairwise_map.mp uniq
      intro a ha b hb
      exact List.Pairwise.forall_of_forall_of_flip (R := fun a b : Stored => a.id = b.id → a = b)
        (fun _ _ _ => rfl) (pairs.imp (fun h g => (h g).elim))
        (pairs.imp (fun h g => (h g.symm).elim)) ha hb
    exact inj x hx r hr e ▸ h
  · exact fun h => ⟨r,List.mem_filter.mpr ⟨hr,h⟩,rfl⟩

theorem cleanExact (t : Tables) (n : Nat) (u : Unique t) (head : t.disk.queue.head? = some n) :
    cleaned t [n].contains (t.disk.witness.filter (keys t.disk n).contains).contains
      (keys t.disk n).contains = target t n := by
  have a : [n].contains = (fun k => k == n) := by funext k; rw [Bool.eq_iff_iff]; simp
  have b : (t.disk.witness.filter (keys t.disk n).contains).contains =
      (fun k => t.disk.witness.contains k && (keys t.disk n).contains k) := by
    funext k
    rw [Bool.eq_iff_iff]; simp
  have c : (t.disk.queue.filter (fun k => !(k == n))) = t.disk.queue.tail := by
    have distinct := u.1
    cases h : t.disk.queue with
    | nil => simp
    | cons x xs =>
      simp [h] at distinct head
      subst x
      simp [List.filter_eq_self]
      grind
  have e : (t.disk.rows.filter (fun r => !(keys t.disk n).contains r.id)) =
      t.disk.rows.filter (fun r => !matchesBatch n r) :=
    List.filter_congr fun r mem => by rw [(keySet _ _ u.2.1).2 r mem]
  have g : (t.disk.witness.filter (fun k => !(t.disk.witness.contains k && (keys t.disk n).contains k))) =
      t.disk.witness.filter (fun k => !(keys t.disk n).contains k) :=
    List.filter_congr fun k mem => by simp [mem]
  unfold cleaned target
  rw [a,b]; simp only [c,e,g]

theorem settlementExact (t : Tables) (n : Nat) (f : Fault) (u : Unique t)
    (head : t.disk.queue.head? = some n) :
    (Complete t n f → tx t n f = (target t n,true)) ∧
    (¬ Complete t n f → tx t n f = (t,false)) := by
  have only : t.disk.queue.filter (· == n) = [n] := by
    have distinct := u.1
    cases h : t.disk.queue with
    | nil => simp [h] at head
    | cons x xs =>
      simp [h] at distinct head
      subst x
      simp [List.filter_eq_nil_iff]
      grind
  let ks := keys t.disk n
  let ns := t.disk.witness.filter ks.contains
  have ok : (f.abort || reject (affected [n] f.delivery).length (affected ns f.native).length
      (affected ks f.pending).length ((affected [n] f.delivery).length + (affected ns f.native).length +
      (affected ks f.pending).length + f.extra) ns.length ks.length) = false ↔ Complete t n f := by
    rw [Bool.or_eq_false_iff,countsExact]
    have aux (xs : List Nat) (p : Nat → Bool) :
        (affected xs p).length = xs.length ↔ ∀ k ∈ xs, p k = true :=
      (affectedExact xs p).trans List.filter_eq_self
    have dd := aux [n] f.delivery
    simp only [List.length_cons,List.length_nil,Nat.zero_add,List.forall_mem_cons,
      List.not_mem_nil,false_implies,implies_true,and_true] at dd
    have nw := aux ns f.native
    simp only [ns,List.mem_filter,List.contains_iff_mem,and_imp] at nw
    have pd := aux ks f.pending
    change _ ↔ f.abort = false ∧ f.extra = 0 ∧ f.delivery n = true ∧
      (∀ k ∈ ks, f.pending k = true) ∧ (∀ k ∈ t.disk.witness, k ∈ ks → f.native k = true)
    grind
  simp only [tx,only,inSubquery _ _ u.2.2 (keySet _ _ u.2.1).1]
  have toKeys : (t.disk.rows.filter fun r => (sqlCleanup (r.state == .settled)
      (r.batch == some n)).1).map Stored.id = ks := rfl
  have toKeys' : (t.disk.rows.filter fun r => (sqlCleanup (r.state == .settled)
      (r.batch == some n)).2).map Stored.id = ks := rfl
  simp only [toKeys,toKeys']
  constructor
  · intro good
    rw [ok.mpr good, ite_eq_right (by decide : false ≠ true)]
    have d : affected [n] f.delivery = [n] := by simp [affected,good.2.2.1]
    have w : affected ns f.native = ns := List.filter_eq_self.mpr fun k h =>
      good.2.2.2.2 k (List.mem_filter.mp h).1 (List.contains_iff_mem.mp (List.mem_filter.mp h).2)
    have p : affected ks f.pending = ks := List.filter_eq_self.mpr good.2.2.2.1
    rw [d,w,p,cleanExact t n u head]
  · intro bad
    have h := mt ok.mp bad
    simp only [Bool.not_eq_false] at h
    rw [ite_eq_left h]

end Runtime.Settlement
