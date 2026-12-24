import Settlement
open Runtime.Settlement Runtime.Journal

-- Same keys as the independent temporary SQL fixtures. For a recovery,
-- older requests and their witnesses must outlive their batch receipt.
def sample (recovery : Bool) (mask fault : Nat) : String :=
  let rows : List Stored := [1,2,3,4].map fun k =>
    ⟨k,1,if recovery && k < 3 then .retired else .settled,some (max 3 k)⟩
  let native := [1,2,3,4].filter (fun k => k == 4 || mask.testBit (k-1))
  let t : Tables := ⟨⟨1,false,rows,[3,4],native,fun _ => none⟩,
      if recovery then [(3,"archive")] else [],fun _ => none,fun _ => none⟩
  let f : Fault := ⟨fun _ => fault != 1,fun k => fault != 2 || k != 3,
    fun k => fault != 3 || k != 3,if fault == 4 then 1 else 0,fault == 5⟩
  let (after,ok) := tx t 3 f
  let d := after.disk
  let keys := [d.queue,d.rows.map Stored.id,d.witness,after.archive.map Prod.fst]
  String.intercalate "|" ((if ok then "1" else "0") :: keys.map
    (fun ks => String.intercalate "," (ks.map toString)))

def main : IO Unit := do
  for recovery in [false,true] do
    for mask in [:8] do
      for fault in [:6] do
        IO.println (sample recovery mask fault)
