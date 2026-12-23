-- Semantics of the loop-free Python and Lua guards translated by language.py.
-- Records are projected to the fields read by each guard. Numeric value and
-- collection contents are irrelevant ONLY in truth tests. No Python overloaded
-- operators or Lua metamethods are used in this fragment.
namespace Runtime.Lang

inductive Lang where | py | lua deriving DecidableEq
inductive V where
  | absent | flag (b : Bool) | text (s : String)
  | number (zero : Bool) | collection (empty : Bool)
  | failed
  deriving DecidableEq, Repr

def truth (lang : Lang) : V → Bool
  | .flag b => b
  | .absent | .failed => false
  | .text s => lang == .lua || !s.isEmpty
  | .number z | .collection z => lang == .lua || !z

-- Terms are pure. A failing term denotes an exception, distinct from nil.
-- Only the selected operand contributes to the result, including exceptions.
def choose (lang : Lang) (p yes no : V) : V :=
  if p == .failed then .failed else if truth lang p then yes else no

def both (lang : Lang) (x y : V) := choose lang x y x
def either (lang : Lang) (x y : V) := choose lang x x y
def same (x y : V) : V :=
  if x == .failed || y == .failed then .failed else .flag (x == y)

def flagType : V → V
  | .flag _ => .flag true
  | .failed => .failed
  | _ => .flag false

def tri : Option Bool → V
  | none => .absent
  | some x => .flag x

def pcall : V → V × V
  | .failed => (.flag false, .text "error")
  | x => (.flag true, x)

theorem shortCircuit (lang : Lang) (rhs : V) :
    both lang (.flag false) rhs = .flag false ∧ either lang (.flag true) rhs = .flag true ∧
    both lang .failed rhs = .failed ∧ either lang .failed rhs = .failed := by
  cases lang <;> exact ⟨rfl, rfl, rfl, rfl⟩

theorem distinctTruth :
    ∀ x ∈ [V.number true, .collection true, .text ""],
      truth .py x = false ∧ truth .lua x = true := by
  simp [truth]

#print axioms shortCircuit
#print axioms distinctTruth
end Runtime.Lang
