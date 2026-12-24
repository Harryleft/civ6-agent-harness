-- Values after JSON decoding. In particular bool is never a strict int.
-- An object retains its fields, including their values, at arbitrary depth.
-- Float payloads need no arithmetic for type validation.
namespace Runtime.Data
inductive Value where
  | null
  | flag (b : Bool)
  | integer (i : Int)
  | floating (bits : UInt64)
  | text (s : String)
  | array (xs : List Value)
  | object (fields : List (String × Value))

def Value.field (v : Value) (k : String) : Value :=
  match v with
  | .object fields => (fields.lookup k).getD .null
  | _ => .null

def Value.has (v : Value) (k : String) : Bool :=
  match v with
  | .object fields => (fields.lookup k).isSome
  | _ => false

def Value.isObject : Value → Bool
  | .object _ => true
  | _ => false

def Value.isText : Value → Bool
  | .text _ => true
  | _ => false

def Value.isArray : Value → Bool
  | .array _ => true
  | _ => false

def Value.isInt : Value → Bool
  | .integer _ => true
  | _ => false

-- Total projections are used only after the extracted guards. The
-- specification below does not use defaults to recognize valid integers.
def Value.number : Value → Int
  | .integer i => i
  | _ => 0

def Value.items : Value → List Value
  | .array xs => xs
  | _ => []

def Value.sameText (v : Value) (s : String) : Bool :=
  match v with
  | .text t => t == s
  | _ => false

def Value.isNull : Value → Bool
  | .null => true
  | _ => false

def Value.isFlag (v : Value) (b : Bool) : Bool :=
  match v with
  | .flag t => t == b
  | _ => false

-- Dict construction from Python's object_pairs_hook. A nested object has
-- already passed the same hook before its value enters this list.
def decodePairs (seen : List (String × Value)) :
    List (String × Value) → Option (List (String × Value))
  | [] => some seen
  | (k,v) :: rest =>
    if (seen.lookup k).isSome then none else decodePairs (seen ++ [(k,v)]) rest

theorem lookupPresent (k : String) (fields : List (String × Value)) :
    (fields.lookup k).isSome = true ↔ k ∈ fields.map Prod.fst := by
  induction fields with
  | nil => simp
  | cons f fs ih =>
    obtain ⟨key,value⟩ := f
    by_cases h : k = key
    · simp [h]
    · simp only [List.lookup,beq_eq_false_iff_ne.mpr h,List.map_cons,List.mem_cons,ih,h,false_or]

theorem strictObject (seen fields : List (String × Value)) (h : (seen.map Prod.fst).Nodup) :
    decodePairs seen fields =
      (if ((seen ++ fields).map Prod.fst).Nodup then some (seen ++ fields) else none) := by
  induction fields generalizing seen with
  | nil => simp [decodePairs,h]
  | cons f fs ih =>
    obtain ⟨k,v⟩ := f
    simp only [decodePairs,lookupPresent]
    split
    · rename_i dup
      have bad : ¬ ((seen ++ (k,v) :: fs).map Prod.fst).Nodup := by
        simp only [List.map_append,List.map_cons,List.nodup_append]
        intro ok
        exact ok.2.2 k dup k (by simp) rfl
      simp only [bad, ite_false]
    · rename_i fresh
      have ok : ((seen ++ [(k,v)]).map Prod.fst).Nodup := by
        simp [List.nodup_append,h]
        simp at fresh
        grind
      rw [ih _ ok]
      simp

#print axioms strictObject
end Runtime.Data
