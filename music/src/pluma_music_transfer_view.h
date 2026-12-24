/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#pragma once

#include "ui/wrap/vertical_layout.h"

namespace Window {
class SessionController;
} // namespace Window

namespace PlumaMusic {

class Transfers;

// The page of the lists that are moved from other services: the ways to move
// one and where each of them is.
class TransfersView final : public Ui::VerticalLayout {
public:
	TransfersView(
		QWidget *parent,
		not_null<Window::SessionController*> controller);
	~TransfersView();

private:
	void setupLink();
	void refresh();
	void refreshServices();
	void refreshList();

	const not_null<Window::SessionController*> _controller;
	const not_null<Transfers*> _transfers;
	const not_null<Ui::VerticalLayout*> _services;
	const not_null<Ui::VerticalLayout*> _ways;
	const not_null<Ui::VerticalLayout*> _list;
	QString _shownServices;
	std::vector<int64> _shownList;
	bool _shownRunning = false;
	rpl::event_stream<> _updates;

};

} // namespace PlumaMusic
