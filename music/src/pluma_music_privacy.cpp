/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_privacy.h"

#include "lang/lang_keys.h"

namespace PlumaMusic {

auto ListeningPrivacyController::key() const -> Key {
	return Key::PlumaListening;
}

rpl::producer<QString> ListeningPrivacyController::title() const {
	return tr::lng_pluma_music_listening_privacy();
}

rpl::producer<QString> ListeningPrivacyController::optionsTitleKey() const {
	return tr::lng_pluma_music_listening_who();
}

rpl::producer<TextWithEntities> ListeningPrivacyController::warning() const {
	return tr::lng_pluma_music_listening_about(tr::marked);
}

rpl::producer<QString> ListeningPrivacyController::exceptionButtonTextKey(
		Exception exception) const {
	switch (exception) {
	case Exception::Always:
		return tr::lng_pluma_music_listening_always();
	case Exception::Never:
		return tr::lng_pluma_music_listening_never();
	}
	Unexpected("Invalid exception value.");
}

rpl::producer<QString> ListeningPrivacyController::exceptionBoxTitle(
		Exception exception) const {
	return exceptionButtonTextKey(exception);
}

auto ListeningPrivacyController::exceptionsDescription() const
-> rpl::producer<QString> {
	return tr::lng_pluma_music_listening_exceptions();
}

} // namespace PlumaMusic
