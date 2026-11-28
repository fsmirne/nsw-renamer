$project = $PSScriptRoot
$env:PYTHONPATH = $project
python -m nsw_renamer --keys "$project\prod.keys" --title-keys "$project\title.keys" @args
