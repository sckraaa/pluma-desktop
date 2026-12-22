/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_media.h"

#include "data/data_photo.h"
#include "data/data_photo_media.h"
#include "data/data_session.h"
#include "dialogs/ui/dialogs_message_view.h"
#include "history/history.h"
#include "history/history_item.h"
#include "history/view/history_view_element.h"
#include "history/view/history_view_item_preview.h"
#include "lang/lang_keys.h"
#include "pluma_music/pluma_music_bubble.h"
#include "storage/storage_shared_media.h"
#include "ui/text/text_utilities.h"
#include "styles/style_dialogs.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

[[nodiscard]] TextWithEntities WithCaption(
		TextWithEntities type,
		const TextWithEntities &caption) {
	auto media = Ui::Text::Colorized(std::move(type));
	return caption.text.isEmpty()
		? media
		: tr::lng_dialogs_text_media(
			tr::now,
			lt_media_part,
			tr::lng_dialogs_text_media_wrapped(
				tr::now,
				lt_media,
				std::move(media),
				tr::marked),
			lt_caption,
			st::wrap_rtl(caption),
			tr::marked);
}

} // namespace

QString SongName(const QString &performer, const QString &title) {
	return (performer.isEmpty() || title.isEmpty())
		? (performer + title)
		: (performer + u" \u2013 "_q + title);
}

MessageMedia::MessageMedia(not_null<HistoryItem*> parent, Content content)
: Media(parent)
, _content(std::move(content)) {
}

std::unique_ptr<Data::Media> MessageMedia::Create(
		not_null<HistoryItem*> parent,
		const MTPDmessageMediaPlumaTrack &data) {
	auto track = ParseTrack(&parent->history()->owner(), data.vtrack());
	const auto from = data.vstart_ts().value_or_empty();
	const auto known = (from > 0)
		&& (!track.duration || from < track.duration);
	return std::make_unique<MessageMedia>(parent, TrackContent{
		.track = std::move(track),
		.startFrom = known ? from : 0,
	});
}

std::unique_ptr<Data::Media> MessageMedia::Create(
		not_null<HistoryItem*> parent,
		const MTPDmessageMediaPlumaAlbum &data) {
	return std::make_unique<MessageMedia>(
		parent,
		ParseAlbum(&parent->history()->owner(), data.valbum()));
}

std::unique_ptr<Data::Media> MessageMedia::Create(
		not_null<HistoryItem*> parent,
		const MTPDmessageMediaPlumaPlaylist &data) {
	return std::make_unique<MessageMedia>(
		parent,
		ParsePlaylist(&parent->history()->owner(), data.vplaylist()));
}

const MessageMedia *MessageMedia::Of(not_null<const HistoryItem*> item) {
	return dynamic_cast<const MessageMedia*>(item->media());
}

auto MessageMedia::content() const -> const Content & {
	return _content;
}

const Track *MessageMedia::track() const {
	const auto content = std::get_if<TrackContent>(&_content);
	return content ? &content->track : nullptr;
}

TimeId MessageMedia::startFrom() const {
	const auto content = std::get_if<TrackContent>(&_content);
	return content ? content->startFrom : 0;
}

QString MessageMedia::name() const {
	return v::match(_content, [](const TrackContent &data) {
		return SongName(data.track.performer, data.track.title);
	}, [](const Album &data) {
		return SongName(data.performer, data.title);
	}, [](const Playlist &data) {
		return data.title;
	});
}

QString MessageMedia::kindAndName() const {
	return v::match(_content, [&](const TrackContent &) {
		return name();
	}, [&](const Album &) {
		return tr::lng_pluma_music_album(tr::now) + u": "_q + name();
	}, [&](const Playlist &) {
		return tr::lng_pluma_music_playlist(tr::now) + u": "_q + name();
	});
}

PhotoData *MessageMedia::cover() const {
	return v::match(_content, [](const TrackContent &data) {
		return data.track.cover;
	}, [](const Album &data) {
		return data.cover;
	}, [](const Playlist &data) {
		return data.cover;
	});
}

std::unique_ptr<Data::Media> MessageMedia::clone(
		not_null<HistoryItem*> parent) {
	return std::make_unique<MessageMedia>(parent, _content);
}

Storage::SharedMediaTypesMask MessageMedia::sharedMediaTypes() const {
	// As the server counts them: a track is music, a card is not.
	return track()
		? Storage::SharedMediaTypesMask(Storage::SharedMediaType::MusicFile)
		: Storage::SharedMediaTypesMask();
}

bool MessageMedia::hasReplyPreview() const {
	return (cover() != nullptr);
}

Image *MessageMedia::replyPreview() const {
	const auto photo = cover();
	return photo ? photo->getReplyPreview(parent()) : nullptr;
}

bool MessageMedia::replyPreviewLoaded() const {
	const auto photo = cover();
	return !photo || photo->replyPreviewLoaded(false);
}

auto MessageMedia::toPreview(ToPreviewOptions options) const -> ItemPreview {
	const auto caption = (options.hideCaption || options.ignoreMessageText)
		? TextWithEntities()
		: Dialogs::Ui::DialogsPreviewText(options.translated
			? parent()->translatedText()
			: parent()->originalText());
	return {
		.text = WithCaption(
			Ui::Text::IconEmoji(
				&st::dialogsMiniAudioIcon
			).append(kindAndName()),
			caption),
	};
}

TextWithEntities MessageMedia::notificationText() const {
	return WithCaption({ kindAndName() }, parent()->originalText());
}

QString MessageMedia::pinnedTextSubstring() const {
	return v::match(_content, [](const TrackContent &) {
		return tr::lng_pluma_music_pinned_track(tr::now);
	}, [](const Album &) {
		return tr::lng_pluma_music_pinned_album(tr::now);
	}, [](const Playlist &) {
		return tr::lng_pluma_music_pinned_playlist(tr::now);
	});
}

TextForMimeData MessageMedia::clipboardText() const {
	auto result = TextForMimeData::Simple(kindAndName());
	if (auto caption = parent()->clipboardText(); !caption.empty()) {
		result.append('\n').append(std::move(caption));
	}
	return result;
}

bool MessageMedia::allowsEditCaption() const {
	return false;
}

bool MessageMedia::updateInlineResultMedia(const MTPMessageMedia &media) {
	return false;
}

bool MessageMedia::updateSentMedia(const MTPMessageMedia &media) {
	// What was sent comes from the server alone, there is no local one.
	return false;
}

std::unique_ptr<HistoryView::Media> MessageMedia::createView(
		not_null<HistoryView::Element*> message,
		not_null<HistoryItem*> realParent,
		HistoryView::Element *replacing) {
	return v::match(_content, [&](const TrackContent &data)
		-> std::unique_ptr<HistoryView::Media> {
		return std::make_unique<TrackBubble>(
			message,
			realParent,
			data.track,
			data.startFrom);
	}, [&](const Album &data) -> std::unique_ptr<HistoryView::Media> {
		return std::make_unique<CardBubble>(message, data);
	}, [&](const Playlist &data) -> std::unique_ptr<HistoryView::Media> {
		return std::make_unique<CardBubble>(message, data);
	});
}

} // namespace PlumaMusic
