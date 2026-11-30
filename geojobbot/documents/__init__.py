"""Application documents: the owner's CV and motivation letter, prepared for one job without changing a fact.

The master documents are the owner's own and stay the authority. They are kept, with a hash of each, in a private folder
outside this repository (APPLICATIONS_DIR, default `../applications` beside the repository): this code holds no personal
data. For each job the engine decides, document by document:

  tailored     a copy whose only changes are of order (CV) or of the addressee, date and position (letter)
  original     the master, unchanged
  review       something the owner must decide or supply; nothing misleading is produced

and writes `changes_report.json` beside the documents, with every change, its source in the master, and the checks run.
"""
