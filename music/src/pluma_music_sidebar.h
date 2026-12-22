/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once
#pragma once

#include "pluma_music/pluma_music_page.h"

namespace Ui {
class AbstractButton;
} // namespace Ui

namespace PlumaMusic {

// The parts of the section and the person's playlists, in the column of the
// chats list while the pages open beside it.
class Sidebar final : public Ui::VerticalLayout {
public:
	Sidebar(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		const std::vector<Playlist> &playlists,
		std::optional<Error> error);
	~Sidebar();

	// The row of the page that is open, or of the one it was opened from.
	void setChosen(const PageId &page, const PageId &root);

	[[nodiscard]] rpl::producer<PageId> choices() const;
	[[nodiscard]] rpl::producer<> retries() const;

private:
	class Row;

	struct RowDescriptor;

	void addRow(PageId id, RowDescriptor descriptor);
	void addHeader();

	const not_null<Window::SessionController*> _controller;
	std::vector<std::pair<PageId, not_null<Row*>>> _rows;
	rpl::event_stream<PageId> _choices;
	rpl::event_stream<> _retries;

};

// Leads from the section to the chats, on glass at the bottom of the column.
[[nodiscard]] object_ptr<Ui::AbstractButton> CreateChatsPill(
	QWidget *parent,
	not_null<QWidget*> source);

} // namespace PlumaMusic
