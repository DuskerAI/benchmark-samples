# Yard Control · signed drayage record R-41

`desk/paper/<sailing>-ROADS.png` shows movements **as run** after pier inspection. Include every pallet, even a destruction lot sent to the destructor. The four bays are separate schematics, not a scale map. The numbered squares are dispatches **1–24 in ascending pallet serial order within the sailing** (1 = lowest three-digit serial), not survey receipts. Each circled letter is an outbound gate in that bay.

Report `roads` as one string: the passage codes in travel order, then `-` and the gate letter. Keep repeated codes. With no codes before gate F, for instance, enter `-F`.

## Follow the driver

Start at the numbered square. Follow the dark road, including any hairpin or return to a previous junction. Plain bends have no code. Zoom in at each control; make a new entry on **every** passage, even on a second visit by another arm.

* **Bridge** — An orange deck with a white stripe carries one road across a gap in the other. Stay on the same road, leaving by the opposite arm: `D` on the deck, `U` underneath. No transfers.
* **Divider** — A solid orange bar splits a dark round junction. Take the only other road on your side of the bar. Record `L` for a driver's left turn or `R` for right. Judge the turn at the junction, not by where the road eventually goes.
* **Rotary** — Follow the white curved arrow on the orange island: `C` clockwise, `A` anticlockwise. Count the short white breaks across **your approach** just outside the island. One, two or three breaks order the first, second or third exit respectively. Starting just past your approach in the arrow's direction, count **only unbroken arms** as exits. Skip every arm with breaks; those are entries. Record the rotary once, not once per arm passed.
* **Weigh strip** — A solid orange triangle on the road gives `W` only when travelling towards its point (base first). Pass it the other way without an entry.
* **Permit window** — A small orange ring on a stem beside the road gives `P` only on the driver's **right**. A window on the left serves traffic the other way. Neither roadside control changes your course.

Example: Arrive at a clockwise rotary over two white breaks. The next arms clockwise are barred, clear, barred, clear: take the last of these, the second clear exit. Pass a triangle point first, a window on the right, then go under a bridge. At a divider enter from the top and leave towards the right edge of the page (driver's left). Finish at gate B. The record is `CPUL-B`.
