/*
 * macrun: FSCopyObjectSync for Darling's CarbonCore (File Manager).
 * Included at the end of CarbonCore/FileManager.cpp so it can use that
 * file's FSRef <-> path helpers. Copies with copyfile(3), recursively.
 */
#include <copyfile.h>

extern "C" OSStatus FSCopyObjectSync(const FSRef* source, const FSRef* destDir, CFStringRef destName, FSRef* target, OptionBits options)
{
	std::string src, dir;
	if (!source || !destDir)
		return paramErr;
	if (!FSRefMakePath(source, src) || !FSRefMakePath(destDir, dir))
		return fnfErr;

	std::string name;
	if (destName) {
		CFIndex len = CFStringGetMaximumSizeForEncoding(CFStringGetLength(destName), kCFStringEncodingUTF8) + 1;
		std::vector<char> buf(len);
		if (!CFStringGetCString(destName, buf.data(), len, kCFStringEncodingUTF8))
			return paramErr;
		name = buf.data();
	} else {
		std::vector<char> tmp(src.begin(), src.end());
		tmp.push_back(0);
		name = basename(tmp.data());
	}
	if (name.empty() || name.find('/') != std::string::npos)
		return bdNamErr;

	std::string dst = dir + "/" + name;
	struct stat st;
	if (lstat(dst.c_str(), &st) == 0) {
		if (!(options & 0x01 /* kFSFileOperationOverwrite */))
			return dupFNErr;
	}

	copyfile_flags_t flags = COPYFILE_ALL | COPYFILE_RECURSIVE | COPYFILE_NOFOLLOW_SRC;
	if (copyfile(src.c_str(), dst.c_str(), NULL, flags) != 0) {
		switch (errno) {
		case ENOENT: return fnfErr;
		case EACCES: case EPERM: return permErr;
		case ENOSPC: return dskFulErr;
		case EEXIST: return dupFNErr;
		default: return ioErr;
		}
	}

	if (target) {
		Boolean isDir;
		return FSPathMakeRef((const uint8_t*) dst.c_str(), target, &isDir);
	}
	return noErr;
}
