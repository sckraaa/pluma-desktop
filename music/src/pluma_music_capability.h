/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "scheme.h"

namespace PlumaMusic {

// The version of the capability "music" (music/pluma_own.tl, the lines the
// patch adds to api.tl) this build declares to the server, as pluma_music in
// the params of initConnection. The server sends the section's constructors
// only to a session that declares it, so it stays 0, which declares nothing,
// until the app shows a track, an album and a playlist in a message; task
// 156 of the server repository makes it 1.
inline constexpr auto kCapability = 0;

// The params of initConnection with the capability, if there is one.
[[nodiscard]] inline MTPVector<MTPJSONObjectValue> WithCapability(
		const MTPVector<MTPJSONObjectValue> &params) {
	if constexpr (kCapability > 0) {
		auto list = params.v;
		list.push_back(MTP_jsonObjectValue(
			MTP_string("pluma_music"),
			MTP_jsonNumber(MTP_double(kCapability))));
		return MTP_vector<MTPJSONObjectValue>(std::move(list));
	} else {
		return params;
	}
}

} // namespace PlumaMusic
