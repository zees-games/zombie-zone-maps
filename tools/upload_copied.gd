extends SceneTree
## Publish a pack version that is already built (manifest.json, objects/, bundles/ in OUT) through a site's pack API.
## upload_store.py --from-origin runs it inside the gs-cloud project; an unfinished claim of the same version is reused,
## and a version that is published already is a success.
##   godot --headless --path gs-cloud --script tools/upload_copied.gd -- SITE TOKEN_FILE REPO VERSION OUT FILES BYTES


func _initialize() -> void:
	quit(_run(OS.get_cmdline_user_args()))


func _run(args: PackedStringArray) -> int:
	if args.size() != 7:
		printerr("upload_copied: needs SITE TOKEN_FILE REPO VERSION OUT FILES BYTES")
		return 2
	var up := GSCloudUploader.new()
	up.site = args[0]
	up.token_file = args[1]
	var claim: GSResult = up.claim(args[2], args[3], int(args[5]), int(args[6]))
	if not claim.ok and claim.error.detail == "version_taken":
		claim = _open_claim(up, args[2], args[3], claim)
	if claim.ok and claim.value.get("ready", false):
		print("upload_copied: %s@%s is published already" % [args[2], args[3]])
		return 0
	if not claim.ok:
		printerr("upload_copied: claim: %s" % claim.error)
		return 1
	var id := int(claim.value["id"])
	var sent: GSResult = up.upload(args[4], id)
	if not sent.ok:
		printerr("upload_copied: claim %d stays open: %s" % [id, sent.error])
		return 1
	print("upload_copied: %s@%s claim %d %s" % [args[2], args[3], id, sent.value])
	return 0 if str(sent.value["status"]) == "READY" else 1


func _open_claim(up: GSCloudUploader, repo: String, version: String, taken: GSResult) -> GSResult:
	var listed: GSResult = up.versions(repo)
	if not listed.ok:
		return listed
	for row: Dictionary in listed.value:
		var status := str(row.get("status", ""))
		if str(row.get("version", "")) == version and status in ["PENDING", "READY"]:
			return GSResult.success({"id": int(row["id"]), "ready": status == "READY"})
	return taken
