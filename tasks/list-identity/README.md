# list-identity · public calibration task 001

Repair the model used by a SwiftUI list. Selecting an item must keep the same
logical item selected after any reorder, insertion or rename. Titles can repeat.
Replacing the list with one missing the selected item must clear selection
permanently until another selection. Invalid positions clear selection.
Keep the existing API and edit only Selection.swift. IDs are unique.
