import Programs

namespace Runtime.Machine
open Runtime.Lang

def Returns (l : Lang) (e : Expr) (v : V) := Path l (.eval e,[]) (.ret v,[])

theorem reasonExecution (b q m a : Option Bool) (v : V) :
    (Returns .lua (luaReasonCode b q m a) v ↔ v = priority b q m a) ∧
    (Returns .py (pyReasonCode b q m a) v ↔ v = priority b q m a) := by
  have h := reasonExact b q m a
  unfold Returns
  rw [machineExact,machineExact]
  exact ⟨by rw [← h.1]; rfl,by rw [← h.2.1]; rfl⟩

theorem statusExecution (a c p : Option Bool) (errors : Bool) (r : Local) (v : V) :
    (Returns .py (pyReadyCode a c p errors r) v ↔ v = pyReady a c p errors r) ∧
    (Returns .py (pyPhaseCode a c p errors r) v ↔ v = pyPhase a c p errors r) := by
  unfold Returns
  rw [machineExact,machineExact]
  exact ⟨Iff.rfl,Iff.rfl⟩

theorem advanceExecution (before : Nat) (after : Option Nat) (a c p : Option Bool)
    (errors sameWorld : Bool) (r : Local) :
    (∃ v, Returns .py (pyReadyCode a c p errors r) v ∧
        Returns .py (pyAdvanceCode before after v sameWorld) (.flag true)) ↔
      (∃ n, after = some n ∧ before < n) ∧ a = some true ∧ c = some true ∧
        p = some false ∧ errors = false ∧ r ≠ .unknown ∧ sameWorld = true := by
  have ready (v) := (statusExecution a c p errors r v).1
  have advance (v) : Returns .py (pyAdvanceCode before after v sameWorld) (.flag true) ↔
      pyAdvance before after v sameWorld = .flag true :=
    (machineExact ..).trans eq_comm
  simp only [ready,exists_eq_left,advance,advanceExact,(statusExact ..).1,
    coreReady,Bool.and_eq_true,beq_iff_eq,bne_iff_ne,Bool.not_eq_true',and_assoc]

end Runtime.Machine
