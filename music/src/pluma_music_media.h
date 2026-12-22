/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "data/data_media_types.h"
#include "pluma_music/pluma_music_types.h"

namespace Data {
class PhotoMedia;
} // namespace Data

namespace PlumaMusic {

// The media of a message with a track, an album or a playlist of the section:
// what the server took of the catalog when it was sent. It has no document,
// the player asks for the one of the track when it is played.
class MessageMedia final : public Data::Media {
public:
	struct TrackContent {
		Track track;
		TimeId startFrom = 0; // The timecode, none if zero.
	};
	using Content = std::variant<TrackContent, Album, Playlist>;

	MessageMedia(not_null<HistoryItem*> parent, Content content);

	[[nodiscard]] static std::unique_ptr<Data::Media> Create(
		not_null<HistoryItem*> parent,
		const MTPDmessageMediaPlumaTrack &data);
	[[nodiscard]] static std::unique_ptr<Data::Media> Create(
		not_null<HistoryItem*> parent,
		const MTPDmessageMediaPlumaAlbum &data);
	[[nodiscard]] static std::unique_ptr<Data::Media> Create(
		not_null<HistoryItem*> parent,
		const MTPDmessageMediaPlumaPlaylist &data);
	[[nodiscard]] static const MessageMedia *Of(
		not_null<const HistoryItem*> item);

	[[nodiscard]] const Content &content() const;
	[[nodiscard]] const Track *track() const;
	[[nodiscard]] TimeId startFrom() const;
	// "Performer - Title" of a track or an album, the title of a playlist.
	[[nodiscard]] QString name() const;

	std::unique_ptr<Data::Media> clone(
		not_null<HistoryItem*> parent) override;
	Storage::SharedMediaTypesMask sharedMediaTypes() const override;
	bool hasReplyPreview() const override;
	Image *replyPreview() const override;
	bool replyPreviewLoaded() const override;
	ItemPreview toPreview(ToPreviewOptions options) const override;
	TextWithEntities notificationText() const override;
	QString pinnedTextSubstring() const override;
	TextForMimeData clipboardText() const override;
	bool allowsEditCaption() const override;
	bool updateInlineResultMedia(const MTPMessageMedia &media) override;
	bool updateSentMedia(const MTPMessageMedia &media) override;
	std::unique_ptr<HistoryView::Media> createView(
		not_null<HistoryView::Element*> message,
		not_null<HistoryItem*> realParent,
		HistoryView::Element *replacing = nullptr) override;

private:
	[[nodiscard]] PhotoData *cover() const;
	// The name with what it is: a playlist is not told from its title alone.
	[[nodiscard]] QString kindAndName() const;

	const Content _content;

};

[[nodiscard]] QString SongName(const QString &performer, const QString &title);

} // namespace PlumaMusic
