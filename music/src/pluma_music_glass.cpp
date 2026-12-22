/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_glass.h"

#include "ui/image/image_prepare.h"
#include "ui/widgets/shadow.h"
#include "ui/painter.h"
#include "ui/ui_utility.h"
#include "window/themes/window_theme.h"
#include "styles/style_pluma_music.h"
#include "styles/style_widgets.h"

namespace PlumaMusic {
namespace {

// What is below is painted that much smaller: it is blurred anyway.
constexpr auto kGlassScale = 4;
constexpr auto kGlassBlur = 6;
constexpr auto kBackgroundScale = 8;

// The light of the corners: green of Pluma at the left, blue at the right.
constexpr auto kLightLeft = QRgb(0x9DBB9FU);
constexpr auto kLightRight = QRgb(0x6FA4D8U);

} // namespace

void PageBackground::paint(QPainter &p, QSize size, QRect clip) {
	const auto color = st::windowBg->c;
	if (_size != size || _color != color) {
		_size = size;
		_color = color;
		const auto small = QSize(
			std::max(size.width() / kBackgroundScale, 1),
			std::max(size.height() / kBackgroundScale, 1));
		_cache = QImage(small, QImage::Format_RGB32);
		_cache.fill(color);
		auto q = QPainter(&_cache);
		const auto light = [&](QPointF center, float64 radius, QRgb rgb) {
			auto gradient = QRadialGradient(center, radius);
			auto from = QColor(rgb);
			from.setAlphaF(Window::Theme::IsNightMode() ? 0.12 : 0.18);
			gradient.setColorAt(0., from);
			from.setAlphaF(0.);
			gradient.setColorAt(1., from);
			q.fillRect(_cache.rect(), gradient);
		};
		const auto width = float64(small.width());
		const auto height = float64(small.height());
		light({ 0., height * 0.45 }, width * 0.45, kLightLeft);
		light({ width, height }, width * 0.5, kLightRight);
	}
	auto hq = PainterHighQualityEnabler(p);
	p.setClipRect(clip);
	p.drawImage(QRect(QPoint(), size), _cache);
	p.setClipping(false);
}

void PaintGlass(
		QPainter &p,
		not_null<QWidget*> widget,
		not_null<QWidget*> source,
		QRect rect,
		int radius) {
	const auto small = QSize(
		std::max((rect.width() + kGlassScale - 1) / kGlassScale, 1),
		std::max((rect.height() + kGlassScale - 1) / kGlassScale, 1));
	auto image = QImage(small, QImage::Format_ARGB32_Premultiplied);
	image.fill(st::windowBg->c);
	{
		auto q = QPainter(&image);
		q.setRenderHint(QPainter::SmoothPixmapTransform);
		q.scale(1. / kGlassScale, 1. / kGlassScale);
		const auto shift = source->mapFromGlobal(
			widget->mapToGlobal(rect.topLeft()));
		source->render(
			&q,
			QPoint(),
			QRegion(QRect(shift, rect.size())),
			QWidget::DrawChildren | QWidget::IgnoreMask);
	}
	image = Images::BlurLargeImage(std::move(image), kGlassBlur);

	const auto night = Window::Theme::IsNightMode();
	auto hq = PainterHighQualityEnabler(p);
	auto path = QPainterPath();
	path.addRoundedRect(rect, radius, radius);
	p.save();
	p.setClipPath(path);
	p.drawImage(
		QRect(rect.topLeft(), small * kGlassScale),
		image);
	auto tint = st::plumaMusicGlassBg->c;
	tint.setAlphaF(night ? 0.72 : 0.76);
	p.fillRect(rect, tint);
	p.restore();

	// Light falls on its upper edge.
	auto edge = QLinearGradient(
		QPointF(0, rect.y()),
		QPointF(0, rect.y() + rect.height()));
	edge.setColorAt(0., QColor(255, 255, 255, night ? 56 : 230));
	edge.setColorAt(1., night
		? QColor(255, 255, 255, 22)
		: QColor(0, 0, 0, 26));
	p.setPen(QPen(QBrush(edge), 1.));
	p.setBrush(Qt::NoBrush);
	p.drawRoundedRect(
		QRectF(rect).marginsRemoved({ 0.5, 0.5, 0.5, 0.5 }),
		radius - 0.5,
		radius - 0.5);
}

not_null<Ui::RpWidget*> CreateGlassShadow(
		not_null<Ui::RpWidget*> glass,
		int radius) {
	const auto result = Ui::CreateChild<Ui::RpWidget>(
		glass->parentWidget());
	result->setAttribute(Qt::WA_TransparentForMouseEvents);
	const auto &st = st::plumaMusicGlassShadow;
	const auto extend = Ui::BoxShadow::ExtendFor(st);
	const auto shadow = result->lifetime().make_state<Ui::BoxShadow>(st);
	result->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(result);
		const auto box = result->rect().marginsRemoved(extend);
		auto around = QPainterPath();
		around.addRect(result->rect());
		auto inside = QPainterPath();
		inside.addRoundedRect(box, radius, radius);
		p.setClipPath(around.subtracted(inside));
		shadow->paint(p, box, radius);
	}, result->lifetime());
	glass->geometryValue() | rpl::on_next([=](QRect geometry) {
		result->setGeometry(geometry.marginsAdded(extend));
	}, result->lifetime());
	glass->shownValue() | rpl::on_next([=](bool shown) {
		result->setVisible(shown);
	}, result->lifetime());
	return result;
}

GlassButton::GlassButton(
	QWidget *parent,
	not_null<QWidget*> source,
	const style::icon &icon)
: AbstractButton(parent)
, _source(source)
, _icon(icon) {
	resize(st::plumaMusicGlassButton, st::plumaMusicGlassButton);
}

void GlassButton::onStateChanged(State was, StateChangeSource source) {
	update();
}

void GlassButton::paintEvent(QPaintEvent *e) {
	auto p = QPainter(this);
	PaintGlass(p, this, _source, rect(), height() / 2);
	if (isOver() || isDown()) {
		auto hq = PainterHighQualityEnabler(p);
		auto over = st::windowFg->c;
		over.setAlphaF(isDown() ? 0.16 : 0.08);
		p.setPen(Qt::NoPen);
		p.setBrush(over);
		p.drawEllipse(rect());
	}
	_icon.paintInCenter(p, rect());
}

} // namespace PlumaMusic
